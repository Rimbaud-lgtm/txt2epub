"""Pydantic response schemas; chapter bodies never cross the API boundary."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class HealthResponse(StrictModel):
    ok: Literal[True] = True
    service: str = "txt2epub-api"


class AnalyzeStatistics(StrictModel):
    total_lines: int = Field(alias="totalLines", ge=0)
    total_words: int = Field(alias="totalWords", ge=0)


class AnalyzeResponse(StrictModel):
    title: str
    author: str
    encoding: str
    chapter_count: int = Field(alias="chapterCount", ge=0)
    statistics: AnalyzeStatistics
    chapter_titles: list[str] = Field(alias="chapterTitles", max_length=100)


class CloudAnalyzeRequest(StrictModel):
    txt_file_id: str = Field(alias="txtFileID", min_length=1, max_length=2048)
    encoding: str = Field(default="auto", max_length=32)
    purify: bool = True


class CloudConvertRequest(StrictModel):
    txt_file_id: str = Field(alias="txtFileID", min_length=1, max_length=2048)
    cover_file_id: str | None = Field(default=None, alias="coverFileID", max_length=2048)
    title: str | None = Field(default=None, max_length=120)
    author: str | None = Field(default=None, max_length=80)
    encoding: str = Field(default="auto", max_length=32)
    purify: bool = True


class CloudAnalyzeResponse(StrictModel):
    success: Literal[True] = True
    job_id: str = Field(alias="jobId")
    book: AnalyzeResponse


class CloudConvertResponse(StrictModel):
    success: Literal[True] = True
    job_id: str = Field(alias="jobId")
    output_file_id: str = Field(alias="outputFileID")
    output_file_name: str = Field(alias="outputFileName")
    output_file_size: int = Field(alias="outputFileSize", gt=0)
    chapter_count: int = Field(alias="chapterCount", ge=0)
    encoding: str


class ErrorResponse(StrictModel):
    success: Literal[False] = False
    code: str
    message: str
