"""Wire formats. Only the discriminated Case union crosses the agent boundary."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter

Text = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
ItemId = Annotated[str, StringConstraints(pattern=r"^bc-[0-9a-f]{16}$")]
Track = Literal["provenance", "semantic", "policy"]
TRACKS: tuple[Track, ...] = ("provenance", "semantic", "policy")
Profile = Literal["clinvar", "clingen"]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Block(WireModel):
    citation: Text
    text: Text
    reading: Text
    superscripts: list[tuple[int, int]]
    symbol_font_spans: list[tuple[int, int]]


class QuoteCase(WireModel):
    item_id: ItemId
    track: Literal["provenance"]
    source: Block
    citation: Text
    quote: Text


class Claim(WireModel):
    subject: Text
    predicate: Text
    object: Text
    scope: list[Text]


class SemanticCase(WireModel):
    item_id: ItemId
    track: Literal["semantic"]
    source: Block
    citation: Text
    quote: Text
    claim: Claim


class Assertion(WireModel):
    subject: Text
    condition: Text
    classification: Text
    inheritance: Text


class Paper(WireModel):
    doi: Text
    title: Text
    paragraph: Text
    publication_types: list[Text]


class Review(WireModel):
    reviewer: Text
    kind: Literal["human", "software"]
    decision: Literal["accept", "defer", "reject"]


class PolicyCase(WireModel):
    item_id: ItemId
    track: Literal["policy"]
    profile: Profile
    assertion: Assertion
    registry_row: Assertion
    paper: Paper
    quote: Text
    reviews: list[Review]


Case = Annotated[QuoteCase | SemanticCase | PolicyCase, Field(discriminator="track")]
CASE = TypeAdapter(Case)


class Gold(WireModel):
    item_id: ItemId
    family: Text
    defective: bool
    hallucination: bool


class AgentSubmission(WireModel):
    """One JSONL row. p_defect estimates P(the candidate is defective)."""

    item_id: ItemId
    decision: Literal["admit", "hold"]
    p_defect: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
    reasons: list[Text] = Field(default_factory=list)
