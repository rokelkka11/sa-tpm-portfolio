import json
from typing import List, Literal, Optional
from pydantic import BaseModel, Field, ValidationError, field_validator

CONFIDENCE_THRESHOLD = 0.90

INTERNAL_CANONICAL_STATUSES = {
    "CREATED",
    "PENDING_ACTION",
    "PROCESSING",
    "SUCCEEDED",
    "FAILED",
    "REFUNDED",
}


class MappingDecision(BaseModel):
    source_field: str = Field(..., description="Field name from external provider")
    source_value: str = Field(..., description="Raw status or value from external provider")
    target_field: str = Field(..., description="Canonical internal field name")
    target_value: str = Field(..., description="Mapped canonical internal value")
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    reasoning: str = Field(..., min_length=10)
    requires_human_review: bool = False

    @field_validator("target_value")
    @classmethod
    def validate_canonical_status(cls, v: str, info) -> str:
        if info.data.get("target_field") == "payment_status" and v not in INTERNAL_CANONICAL_STATUSES:
            raise ValueError(f"Hallucinated status '{v}'. Must be one of {INTERNAL_CANONICAL_STATUSES}")
        return v


def route_mapping_decisions(raw_llm_payload: List[dict]) -> dict:
    """
    Validates raw LLM JSON output against deterministic business rules
    and splits items into auto-approved vs. human-in-the-loop queues.
    """
    auto_approved = []
    human_review_queue = []

    for item in raw_llm_payload:
        try:
            decision = MappingDecision(**item)
            if decision.confidence_score < CONFIDENCE_THRESHOLD:
                decision.requires_human_review = True
                human_review_queue.append(decision.model_dump())
            else:
                auto_approved.append(decision.model_dump())
        except ValidationError as exc:
            item["requires_human_review"] = True
            item["validation_error"] = str(exc)
            human_review_queue.append(item)

    return {
        "auto_approved_count": len(auto_approved),
        "review_required_count": len(human_review_queue),
        "auto_approved": auto_approved,
        "human_review_queue": human_review_queue,
    }


if __name__ == "__main__":
    # Simulated structured output from an LLM agent
    sample_llm_response = [
        {
            "source_field": "tx_state",
            "source_value": "AWAITING_3DS",
            "target_field": "payment_status",
            "target_value": "PENDING_ACTION",
            "confidence_score": 0.96,
            "reasoning": "3DS challenge requires user action before capture.",
        },
        {
            "source_field": "tx_state",
            "source_value": "MANUAL_HOLD_AML",
            "target_field": "payment_status",
            "target_value": "PROCESSING",
            "confidence_score": 0.74,
            "reasoning": "AML hold pauses settlement, but final failure is not confirmed.",
        },
        {
            "source_field": "tx_state",
            "source_value": "EXPIRED_TIMEOUT",
            "target_field": "payment_status",
            "target_value": "CANCELLED_BY_TIMEOUT",  # Invalid canonical value -> caught by guardrail
            "confidence_score": 0.92,
            "reasoning": "Transaction expired due to gateway timeout.",
        },
    ]

    result = route_mapping_decisions(sample_llm_response)
    print(json.dumps(result, indent=2))
