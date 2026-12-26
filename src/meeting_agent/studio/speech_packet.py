"""Portable, typed draft. File labels and recognized text confer no speaker identity."""

from typing import Literal

from pydantic import Field, field_validator, model_validator

from meeting_agent.schemas import StrictModel

MAX_DURATION = 3 * 60 * 60
Mode = Literal["auto", "zh", "zh_raw", "en", "en_plus"]


class Cue(StrictModel):
    start: float = Field(strict=True, ge=0, le=MAX_DURATION, allow_inf_nan=False)
    end: float = Field(strict=True, gt=0, le=MAX_DURATION, allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=600)

    @field_validator("text")
    @classmethod
    def one_line(cls, value):
        if len(value.splitlines()) != 1 or "\x00" in value or not any(c.isalnum() for c in value):
            raise ValueError("speech_text")
        return value


class Selection(StrictModel):
    start: float = Field(strict=True, ge=0, le=MAX_DURATION, allow_inf_nan=False)
    end: float = Field(strict=True, gt=0, le=MAX_DURATION, allow_inf_nan=False)


class Transcript(StrictModel):
    studio_audio: Literal["v1"]
    mode: Mode
    duration: float = Field(strict=True, gt=0, le=MAX_DURATION, allow_inf_nan=False)
    cues: list[Cue] = Field(max_length=10000)

    selection: Selection | None = None

    @model_validator(mode="after")
    def ordered(self):
        previous = 0.0
        for cue in self.cues:
            if not previous <= cue.start < cue.end <= self.duration:
                raise ValueError("speech_time")
            previous = cue.end
        if self.selection is not None:
            window = self.selection
            if (
                not self.cues
                or window.start not in {0, self.cues[0].start}
                or window.end not in {self.duration, self.cues[-1].end}
                or (window.start == 0 and window.end == self.duration)
            ):
                raise ValueError("speech_selection")
        return self
