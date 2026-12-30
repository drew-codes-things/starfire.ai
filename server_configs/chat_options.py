from pydantic import BaseModel, ConfigDict, Field

MAX_CONTEXT_TOKENS = 2_097_152


class ChatOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temperature: float | None = Field(None, ge=0, le=2)
    top_p: float | None = Field(None, ge=0, le=1)
    top_k: int | None = Field(None, ge=0)
    num_predict: int | None = Field(None, ge=1, le=MAX_CONTEXT_TOKENS)
    num_ctx: int | None = Field(None, ge=256, le=MAX_CONTEXT_TOKENS)
    repeat_penalty: float | None = Field(None, ge=0)
    seed: int | None = Field(None, ge=0)
