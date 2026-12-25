"""What the applicant has told us about themselves. Unset always means "ask", never "guess"."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Job(_Base):
    company: str = ""
    title: str = ""
    start: str = ""
    end: str = ""  # blank means current


class Education(_Base):
    school: str = ""
    degree: str = ""
    major: str = ""
    gpa: str = ""
    grad_date: str = ""


class WorkRight(_Base):
    country: str
    authorized: bool | None = None
    sponsorship_now: bool | None = None
    sponsorship_future: bool | None = None


class Skill(_Base):
    name: str
    years: float


class Language(_Base):
    name: str
    level: str = ""  # Basic, Conversational, Fluent, Native


class Demographics(_Base):
    gender: str = ""
    pronouns: str = ""
    race: str = ""
    hispanic: str = ""
    veteran: str = ""
    disability: str = ""
    orientation: str = ""
    transgender: str = ""


class Profile(_Base):
    first_name: str = ""
    last_name: str = ""
    preferred_name: str = ""
    email: str = ""
    phone: str = ""
    address: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    country: str = ""
    linkedin: str = ""
    github: str = ""
    website: str = ""
    resume_path: str = ""
    cover_letter_path: str = ""
    jobs: list[Job] = Field(default_factory=list)
    job_history_complete: bool = False
    education: list[Education] = Field(default_factory=list)
    work_rights: list[WorkRight] = Field(default_factory=list)
    us_citizen: bool | None = None
    us_permanent_resident: bool | None = None
    citizenships: str = ""  # every country of citizenship, separated by commas
    clearance: str = ""  # "None" when the applicant has none
    noncompete: bool | None = None
    convicted: bool | None = None
    driver_license: bool | None = None
    contact_employer: bool | None = None
    current_salary: str = ""
    employment_type: str = ""
    time_zone: str = ""
    pronunciation: str = ""
    twitter: str = ""
    over_18: bool | None = None
    salary: str = ""
    start_date: str = ""
    relocate: bool | None = None
    onsite: bool | None = None
    travel: bool | None = None
    hear_about: str = ""
    total_years: float | None = None
    skills: list[Skill] = Field(default_factory=list)
    languages: list[Language] = Field(default_factory=list)
    demographics: Demographics = Field(default_factory=Demographics)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def location(self) -> str:
        return ", ".join(x for x in (self.city, self.state, self.country) if x) if self.city else ""

    @property
    def latest_job(self) -> Job | None:
        return self.jobs[0] if self.jobs else None

    @property
    def latest_school(self) -> Education | None:
        return self.education[0] if self.education else None
