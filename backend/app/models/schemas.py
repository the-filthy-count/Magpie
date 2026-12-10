import re
import json
from typing import Literal
from pydantic import SecretStr, BaseModel, Field, ConfigDict, field_validator, model_validator, computed_field
from app.core.security import safe_template

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid')
class Credentials(Strict):
    password: str = Field(min_length=12, max_length=256)
class Login(Strict):
    password: str = Field(min_length=1, max_length=256)
class PasswordChange(Credentials):
    current_password: str = Field(max_length=256)
class DownloadPasswordPatch(Strict):
    password: SecretStr | None = Field(min_length=1, max_length=256)

    @field_validator('password')
    @classmethod
    def safe_password(cls, value):
        if value is not None and any(c in value.get_secret_value() for c in ('\x00','\r','\n')):
            raise ValueError('Download passwords cannot contain NUL or line breaks')
        return value

class FileFilters(Strict):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    enabled: bool = False
    min_size: int = Field(default=0,ge=0,le=1000000000000)
    max_size: int = Field(default=0,ge=0,le=1000000000000)
    min_duration: float = Field(default=0,ge=0,le=31536000)
    max_duration: float = Field(default=0,ge=0,le=31536000)
    qualities: list[Literal['sd','720p','1080p','1440p','4k','8k']] = Field(default_factory=list,max_length=6)
    orientations: list[Literal['landscape','portrait','square']] = Field(default_factory=list,max_length=3)
    include_unknown: bool = True
    probe_metadata: bool = True
    verify_after_download: bool = False

    @model_validator(mode='after')
    def ranges(self):
        if self.max_size and self.min_size>self.max_size or self.max_duration and self.min_duration>self.max_duration:
            raise ValueError('Minimum filter values must not exceed their maximum')
        return self

class DownloadPreview(Strict):
    file_filters: FileFilters | None = None
    url: str = Field(min_length=8,max_length=8192)
    password: SecretStr | None = Field(default=None,min_length=1,max_length=256)

    @field_validator('password')
    @classmethod
    def password_valid(cls,value):return DownloadPasswordPatch.safe_password(value)

class PreviewFile(Strict):
    id: str
    name: str
    size: int | None = None
    available: bool = True
    width: int | None = None
    height: int | None = None
    duration: float | None = None
    orientation: str | None = None
    quality: str | None = None
    filter_match: bool | None = None

class PreviewView(Strict):
    preview_id: str | None = None
    title: str = ''
    files: list[PreviewFile] = Field(default_factory=list)
    single_file: bool = False

class DownloadCreate(Strict):
    file_filters: FileFilters | None = None
    url: str = Field(min_length=8, max_length=8192)
    destination_id: str | None = Field(default=None, min_length=1, max_length=128)
    category: str | None = Field(default=None, min_length=1, max_length=60)
    preview_id: str | None = Field(default=None,pattern=r'^[a-f0-9]{32}$')
    selected_files: list[str] | None = Field(default=None,min_length=1,max_length=2000)

    custom_fields: dict[str, str] = Field(default_factory=dict, max_length=10)
    filename_position: Literal['start','end'] = 'start'
    password: SecretStr | None = Field(default=None, min_length=1, max_length=256)

    @field_validator('password')
    @classmethod
    def password_valid(cls, value):
        return DownloadPasswordPatch.safe_password(value)

    @field_validator('custom_fields')
    @classmethod
    def custom_fields_valid(cls, fields):
        cleaned={}
        for key,value in fields.items():
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_ -]{0,39}',key):
                raise ValueError('Custom field names must start with a letter and use at most 40 letters, numbers, spaces, underscores or hyphens')
            value=value.strip()
            if not value or len(value)>100:
                raise ValueError('Custom field values must contain 1–100 characters')
            cleaned[key]=value
        return cleaned

    @model_validator(mode='after')
    def destination_selector(self):
        if (self.preview_id is None) != (self.selected_files is None):
            raise ValueError('Provide preview_id and selected_files together')
        if self.selected_files is not None and (len(set(self.selected_files))!=len(self.selected_files) or any(not re.fullmatch(r'[a-f0-9]{64}',key) for key in self.selected_files)):
            raise ValueError('Invalid or duplicate selected file identities')
        if (self.destination_id is None) == (self.category is None):
            raise ValueError('Provide exactly one of destination_id or category')
        if self.category is not None:
            self.category = self.category.strip()
            if not self.category:
                raise ValueError('Category cannot be blank')
        return self

class DownloadNamingPatch(Strict):
    custom_fields: dict[str, str] | None = Field(default=None, max_length=10)
    filename_position: Literal['start','end'] | None = None

    @field_validator('custom_fields')
    @classmethod
    def fields_valid(cls, value):
        return DownloadCreate.custom_fields_valid(value) if value is not None else None

    @model_validator(mode='after')
    def require_change(self):
        if self.custom_fields is None and self.filename_position is None:
            raise ValueError('Provide filename fields or their position')
        return self

class DestinationCreate(Strict):
    name: str = Field(min_length=1, max_length=60)
    path: str = Field(max_length=1024)
    description: str = Field(default='', max_length=250)
    icon: Literal['folder', 'image', 'box', 'star', 'video', 'film', 'music', 'headphones', 'camera', 'heart'] = 'folder'
    is_default: bool = False
    organisation: Literal['inherit','organised','flat','flat_gallery','custom'] = 'inherit'
class DestinationPatch(Strict):
    path: str | None = Field(default=None, min_length=1, max_length=1024)
    name: str | None = Field(default=None, min_length=1, max_length=60)
    description: str | None = Field(default=None, max_length=250)
    icon: Literal['folder', 'image', 'box', 'star', 'video', 'film', 'music', 'headphones', 'camera', 'heart'] | None = None
    is_default: bool | None = None
    organisation: Literal['inherit','organised','flat','flat_gallery','custom'] | None = None

class SiteRule(Strict):
    website: str = Field(min_length=1, max_length=253)
    organisation: Literal['organised','flat','flat_gallery','custom'] | None = None
    filename: str | None = None
    retries: int | None = Field(default=None, ge=0, le=20)
    timeout: int | None = Field(default=None, ge=5, le=300)
    rate_limit: int | None = Field(default=None, ge=0, le=1000000000)
    sleep_request: float | None = Field(default=None, ge=0, le=120)

    @field_validator('website')
    @classmethod
    def website_valid(cls, v):
        v=v.strip().lower()
        if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?',v) or '..' in v or any(not x or x.startswith('-') or x.endswith('-') for x in v.split('.')):
            raise ValueError('Use a website hostname without a URL or path')
        return v

    @field_validator('filename')
    @classmethod
    def filename_valid(cls,v):
        return safe_template(v) if v else v

class ArchiveOptions(Strict):
    extract_archives: bool = False
    delete_archives: bool = True
    archive_max_bytes: int = Field(default=107374182400, ge=1048576, le=10995116277760)
    archive_max_files: int = Field(default=10000, ge=1, le=1000000)
    archive_timeout: int = Field(default=3600, ge=60, le=86400)

class Settings(ArchiveOptions):
    file_filters: FileFilters = Field(default_factory=FileFilters)
    concurrency: int = Field(default=2, ge=1, le=5)
    retries: int = Field(default=3, ge=0, le=20)
    timeout: int = Field(default=30, ge=5, le=300)
    rate_limit: int = Field(default=0, ge=0, le=1000000000)
    theme: Literal['dark', 'light', 'system'] = 'dark'
    retention_days: int = Field(default=90, ge=0, le=3650)
    organisation: Literal['organised', 'flat', 'flat_gallery', 'custom'] = 'organised'
    filename: str = ''
    directory: list[str] = Field(default_factory=list, max_length=8)
    advanced: dict = Field(default_factory=dict)
    video_quality: Literal['best','4320','2160','1440','1080','720','480'] = 'best'
    video_format: Literal['best','mp4'] = 'best'
    playlist: Literal['all','single'] = 'all'
    media_filter: Literal['all','images','videos','extensions'] = 'all'
    extensions: list[str] = Field(default_factory=list, max_length=50)
    max_files: int = Field(default=0, ge=0, le=100000)
    max_file_size: int = Field(default=0, ge=0, le=1000000000000)
    subtitles: Literal['off','manual','automatic'] = 'off'
    subtitle_languages: list[str] = Field(default_factory=lambda:['en'], max_length=20)
    schedule_enabled: bool = False
    schedule_start: str = '00:00'
    schedule_end: str = '00:00'
    publish_when_complete: bool = True
    in_progress_path: str = Field(default='', max_length=4096)
    resume_interrupted: bool = False
    site_rules: list[SiteRule] = Field(default_factory=list, max_length=50)

    @field_validator('extensions')
    @classmethod
    def extensions_valid(cls, v):
        if any(not re.fullmatch(r'[A-Za-z0-9]{1,12}',x) for x in v):
            raise ValueError('Extensions must be letters/numbers without dots')
        return list(dict.fromkeys(x.lower() for x in v))

    @field_validator('subtitle_languages')
    @classmethod
    def languages_valid(cls,v):
        if any(not re.fullmatch(r'[A-Za-z0-9-]{1,20}',x) for x in v):
            raise ValueError('Use language codes such as en or en-US')
        return v

    @field_validator('schedule_start','schedule_end')
    @classmethod
    def time_valid(cls,v):
        if not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]',v):
            raise ValueError('Use HH:MM in 24-hour time')
        return v

    @model_validator(mode='after')
    def extras_valid(self):
        if self.media_filter=='extensions' and not self.extensions:
            raise ValueError('Select at least one extension')
        if self.subtitles!='off' and not self.subtitle_languages:
            raise ValueError('Select at least one subtitle language')
        if len({r.website for r in self.site_rules})!=len(self.site_rules):
            raise ValueError('Website defaults must have unique hostnames')
        return self
    @field_validator('filename')
    @classmethod
    def filename_valid(cls, v):
        return safe_template(v) if v else v
    @field_validator('directory')
    @classmethod
    def directory_valid(cls, v):
        return [safe_template(x) for x in v]
    @field_validator('advanced')
    @classmethod
    def advanced_valid(cls, v):
        # Typed allowlist: never pass arbitrary nested config through to gallery-dl.
        limits = {'sleep-request': (0, 120), 'sleep': (0, 120), 'sleep-retries': (0, 300)}
        for key, value in v.items():
            if key not in limits or type(value) not in (int, float) or not limits[key][0] <= value <= limits[key][1]:
                raise ValueError('Advanced keys allowed: sleep-request, sleep, sleep-retries (bounded seconds)')
        return v
class JobView(BaseModel):
    id: str
    url: str
    website: str
    destination_id: str
    destination_name: str
    destination_path: str
    status: Literal['queued','downloading','completed','partially_complete','failed','cancelled','interrupted']
    created_at: str
    started_at: str | None
    completed_at: str | None
    files: int
    total_files: int | None = None
    skipped: int
    previously_downloaded: int = 0
    bytes: int
    speed: float | None
    current_filename: str | None
    file_bytes: int | None
    file_total: int | None
    error: str | None
    attempts: int
    custom_fields: dict[str,str] = Field(default_factory=dict)
    filename_position: Literal['start','end'] = 'start'
    phase: Literal['downloading','counting','processing','extracting','inspecting','publishing','incomplete'] = 'downloading'
    extracted_files: int = 0
    extracted_bytes: int = 0
    filtered_files: int = 0
    file_filters: FileFilters = Field(default_factory=FileFilters)

    @field_validator('file_filters',mode='before')
    @classmethod
    def filters_json(cls,value):return json.loads(value) if isinstance(value,str) else value or {}

    archive_options: ArchiveOptions = Field(default_factory=ArchiveOptions)

    @field_validator('archive_options',mode='before')
    @classmethod
    def archive_options_json(cls,value):
        return json.loads(value) if isinstance(value,str) else value or {}

    cleanup_pending: bool = False
    has_password: bool = False

    @model_validator(mode='before')
    @classmethod
    def password_configured(cls, value):
        if isinstance(value, dict) and 'download_password' in value:
            value = {**value, 'has_password': bool(value['download_password'])}
        return value

    finish_available: bool = False
    staging_path: str | None = None
    engine: Literal['gallery-dl','yt-dlp'] | None = None
    engine_extractor: str | None = None

    @field_validator('custom_fields',mode='before')
    @classmethod
    def custom_fields_json(cls,value):
        return json.loads(value) if isinstance(value,str) else value

    @computed_field(description='File completion from measured bytes, 0–100; confirmed single-file jobs stay at 100 after completion')
    @property
    def file_progress_percent(self) -> float | None:
        from app.core.progress import progress_fields
        return progress_fields(dict(file_bytes=self.file_bytes,file_total=self.file_total,files=self.files,skipped=self.skipped,previously_downloaded=self.previously_downloaded,total_files=self.total_files))['file_progress_percent']

    @computed_field(description='Album completion, 0–100; mirrors file progress for confirmed single-file jobs, otherwise uses handled file counts')
    @property
    def album_progress_percent(self) -> float | None:
        from app.core.progress import progress_fields
        return progress_fields(dict(file_bytes=self.file_bytes,file_total=self.file_total,files=self.files,skipped=self.skipped,previously_downloaded=self.previously_downloaded,total_files=self.total_files))['album_progress_percent']

class DestinationView(DestinationCreate):
    id: str
    accessible: bool
    writable: bool

class ApiTokenCreate(Strict):
    name: str = Field(min_length=1, max_length=60)
    expires_days: int | None = Field(default=90, ge=1, le=365)

class ApiTokenView(BaseModel):
    id: str
    name: str
    created_at: str
    expires_at: float | None

class ApiTokenIssued(ApiTokenView):
    token: str


class NetworkView(BaseModel):
    ip: str | None
    country: str | None
    city: str | None
    isp: str | None
    checked_at: str | None
    stale: bool
    error: str | None
