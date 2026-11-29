from pydantic import BaseModel, ConfigDict, Field


class LibraryFileUploadResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1)
    extension: str = Field(min_length=2)
    content_type: str = Field(min_length=1)
    size_bytes: int = Field(gt=0)
    bucket: str = Field(min_length=1)
    storage_path: str = Field(min_length=1)
    uploaded_by: str = Field(min_length=1)
