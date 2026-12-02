from __future__ import annotations

import logging
import re
from typing import Any, AsyncIterator

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from backend.app.core.config import get_settings

logger = logging.getLogger(__name__)
CLAUSE_END_RE = re.compile(r"(?<=[.!?।,;:])\s+")
MIN_CLAUSE_CHARS = 20


class CallAnalysis(BaseModel):
    interest_level: str = Field(description="One of: high, medium, low, none")
    wants_demo: bool = Field(description="Whether the lead expressed interest in a product demo")
    ready_to_buy: bool = Field(description="Whether the lead is ready to purchase or proceed")
    opted_out: bool = Field(description="Whether the lead asked to be removed or not called again")
    summary: str = Field(description="2-3 sentence concise summary of the call outcome")


def build_llm(streaming: bool = True) -> ChatOpenAI:
    settings = get_settings()
    return ChatOpenAI(
        model=settings.GEMINI_MODEL,
        api_key=settings.RAPIDROUTER_API_KEY or "not-set",
        base_url=settings.RAPIDROUTER_BASE_URL,
        temperature=0.3,
        streaming=streaming,
    )


def create_agent_tools(
    product_info: str,
    booking_link: str | None,
    lead_phone: str,
    on_opt_out: Any = None,
    on_send_booking: Any = None,
):
    @tool
    def give_demo() -> str:
        """Load the product brief to explain the product clearly when the lead shows high interest."""
        if not product_info.strip():
            return "We offer an AI-powered platform that automates outreach and qualification."
        return f"Product Brief:\n{product_info.strip()}\n\nSummarize this naturally in 2-3 short spoken sentences."

    @tool
    def send_booking_link(channel: str = "sms") -> str:
        """Send the demo booking link to the lead via 'sms' or 'whatsapp'."""
        if not booking_link:
            return "No booking link is configured for this campaign; offer to have a specialist follow up."
        if on_send_booking:
            on_send_booking(lead_phone, booking_link, channel)
        return f"Booking link ({booking_link}) queued via {channel} to {lead_phone}."

    @tool
    def mark_opt_out(reason: str = "Lead requested no further calls") -> str:
        """Immediately opt out the lead and add their phone number to the Do-Not-Call list."""
        if on_opt_out:
            on_opt_out(lead_phone, reason)
        return "Lead marked as opted-out and added to DNC. Politely say goodbye and end the call."

    return [give_demo, send_booking_link, mark_opt_out]


class VoiceConversationAgent:
    """LangChain + Gemini 2.5 Flash conversational agent with streaming sentence output & tool calling."""

    def __init__(
        self,
        company_name: str,
        lead_name: str,
        lead_phone: str,
        lead_details: dict[str, Any],
        script: str,
        product_info: str,
        booking_link: str | None = None,
        on_opt_out: Any = None,
        on_send_booking: Any = None,
    ) -> None:
        self.lead_name = lead_name
        self.tools = create_agent_tools(
            product_info=product_info,
            booking_link=booking_link,
            lead_phone=lead_phone,
            on_opt_out=on_opt_out,
            on_send_booking=on_send_booking,
        )
        self.tool_map = {t.name: t for t in self.tools}
        self.llm = build_llm(streaming=True).bind_tools(self.tools)

        system_prompt = (
            f"You are an AI voice sales assistant calling on behalf of {company_name or 'our company'}.\n"
            f"Lead Name: {lead_name}\n"
            f"Lead Details: {lead_details}\n\n"
            f"Campaign Script / Goal:\n{script}\n\n"
            "Voice Guidelines:\n"
            "- Keep responses concise, natural, and conversational (1-3 short sentences per turn).\n"
            "- Never use markdown, bullet points, or emojis since your output is spoken aloud.\n"
            "- If the lead shows high interest, call `give_demo` to load the product brief and explain it briefly.\n"
            "- If they want to book a demo, call `send_booking_link`.\n"
            "- If they ask not to be called again or say stop/unsubscribe, call `mark_opt_out` immediately.\n"
        )
        self.history: list[BaseMessage] = [SystemMessage(content=system_prompt)]

    def record_assistant_spoken(self, spoken_text: str) -> None:
        """Record only what the user actually heard (crucial for barge-in accuracy)."""
        cleaned = spoken_text.strip()
        if cleaned:
            self.history.append(AIMessage(content=cleaned))

    def _pop_ready_clauses(self, buffer: str) -> tuple[list[str], str]:
        """Split buffer on punctuation boundaries once a clause has enough words for natural TTS."""
        ready: list[str] = []
        parts = CLAUSE_END_RE.split(buffer)
        if len(parts) <= 1:
            return ready, buffer
        acc = ""
        for part in parts[:-1]:
            acc = f"{acc} {part}".strip() if acc else part.strip()
            if len(acc) >= MIN_CLAUSE_CHARS:
                ready.append(acc)
                acc = ""
        remainder = f"{acc} {parts[-1]}".strip() if acc else parts[-1]
        return ready, remainder

    async def stream_reply_sentences(self, user_text: str) -> AsyncIterator[str]:
        """Stream Gemini 2.5 Flash tokens and yield spoken clauses as soon as they form."""
        self.history.append(HumanMessage(content=user_text))

        buffer = ""
        tool_calls_accum: list[dict[str, Any]] = []

        async for chunk in self.llm.astream(self.history):
            if chunk.tool_calls:
                tool_calls_accum.extend(chunk.tool_calls)
            text = chunk.content if isinstance(chunk.content, str) else ""
            if text:
                buffer += text
                clauses, buffer = self._pop_ready_clauses(buffer)
                for clause in clauses:
                    yield clause

        if tool_calls_accum:
            self.history.append(AIMessage(content="", tool_calls=tool_calls_accum))
            for tc in tool_calls_accum:
                fn = self.tool_map.get(tc["name"])
                result = fn.invoke(tc.get("args", {})) if fn else "Tool unavailable."
                self.history.append(ToolMessage(content=str(result), tool_call_id=tc["id"]))

            # Stream follow-up spoken response after tool execution
            buffer = ""
            async for chunk in self.llm.astream(self.history):
                text = chunk.content if isinstance(chunk.content, str) else ""
                if text:
                    buffer += text
                    clauses, buffer = self._pop_ready_clauses(buffer)
                    for clause in clauses:
                        yield clause

        if buffer.strip():
            yield buffer.strip()


async def analyze_transcript(transcript: list[dict[str, str]]) -> dict[str, Any]:
    """Use Gemini 2.5 Flash structured output to score a completed call transcript."""
    if not transcript:
        return CallAnalysis(
            interest_level="none",
            wants_demo=False,
            ready_to_buy=False,
            opted_out=False,
            summary="No conversation took place.",
        ).model_dump()

    formatted = "\n".join(f"{turn['role'].upper()}: {turn['text']}" for turn in transcript)
    llm = build_llm(streaming=False).with_structured_output(CallAnalysis)
    prompt = (
        "Analyze the following sales call transcript and extract structured lead qualification fields.\n\n"
        f"{formatted}"
    )
    result: CallAnalysis = await llm.ainvoke(prompt)
    return result.model_dump()
