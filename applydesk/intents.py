"""The fixed vocabulary of things a form field can ask for.

`kind` drives policy:
  fact       answer comes straight from the profile
  derived    answer is computed from the profile and always needs confirmation
  sensitive  voluntary self-identification: only an explicitly saved answer is used
  consent    legal agreement or attestation: never ticked automatically
  open       free text or anything unrecognised: only a saved answer is ever suggested
"""
from __future__ import annotations

INTENTS: dict[str, tuple[str, str]] = {
    "first_name": ("fact", "First name"),
    "last_name": ("fact", "Last name"),
    "full_name": ("fact", "Full name"),
    "preferred_name": ("fact", "Preferred name"),
    "email": ("fact", "Email"),
    "phone": ("fact", "Phone"),
    "address": ("fact", "Street address"),
    "city": ("fact", "City"),
    "state": ("fact", "State or province"),
    "zip": ("fact", "Postal code"),
    "country": ("fact", "Country of residence"),
    "location": ("fact", "Current location"),
    "linkedin": ("fact", "LinkedIn URL"),
    "github": ("fact", "GitHub URL"),
    "website": ("fact", "Website or portfolio"),
    "resume": ("fact", "Resume file"),
    "cover_letter": ("fact", "Cover letter"),
    "current_company": ("fact", "Current or latest employer"),
    "current_title": ("fact", "Current or latest job title"),
    "school": ("fact", "School"),
    "degree": ("fact", "Degree"),
    "major": ("fact", "Field of study"),
    "gpa": ("fact", "GPA"),
    "grad_date": ("fact", "Graduation date"),
    "work_auth": ("fact", "Authorized to work"),
    "sponsorship": ("fact", "Needs visa sponsorship"),
    "citizenship": ("fact", "Citizenship or permanent residency"),
    "clearance": ("derived", "Security clearance"),
    "noncompete": ("derived", "Bound by a non-compete"),
    "conviction": ("derived", "Criminal convictions"),
    "driver_license": ("fact", "Driver's license"),
    "employed_now": ("derived", "Currently employed"),
    "contact_employer": ("derived", "May contact current employer"),
    "current_salary": ("derived", "Current salary"),
    "employment_type": ("derived", "Employment type wanted"),
    "time_zone": ("fact", "Time zone"),
    "pronunciation": ("fact", "Name pronunciation"),
    "twitter": ("fact", "X or Twitter URL"),
    "over_18": ("fact", "At least 18 years old"),
    "salary": ("derived", "Salary expectation"),
    "start_date": ("derived", "Earliest start date"),
    "relocate": ("derived", "Willing to relocate"),
    "located_in": ("derived", "Lives in a named place"),
    "onsite": ("derived", "Willing to work on site"),
    "travel": ("derived", "Willing to travel"),
    "hear_about": ("derived", "How you heard about the job"),
    "referral": ("derived", "Referred by"),
    "prev_employed": ("derived", "Worked at this company before"),
    "prev_applied": ("derived", "Applied or interviewed here before"),
    "years_experience": ("derived", "Years of experience"),
    "language": ("derived", "Language ability"),
    "gender": ("sensitive", "Gender"),
    "pronouns": ("sensitive", "Pronouns"),
    "race": ("sensitive", "Race or ethnicity"),
    "hispanic": ("sensitive", "Hispanic or Latino"),
    "veteran": ("sensitive", "Veteran status"),
    "disability": ("sensitive", "Disability status"),
    "orientation": ("sensitive", "Sexual orientation or LGBTQ+"),
    "transgender": ("sensitive", "Transgender identity"),
    "consent": ("consent", "Agreement or acknowledgement"),
    "other": ("open", "Something else"),
}


def kind(intent: str) -> str:
    return INTENTS[intent][0]


def title(intent: str) -> str:
    return INTENTS[intent][1]
