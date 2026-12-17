"""Program types and their fixed question lists, used to clean scraper output (rag/clean.py).

Each question has a canonical text plus the other wordings seen in portfolios (cohort variants,
the wording in docs/use-cases-for-rag.md). Matching ignores case, whitespace and curly quotes.
Add a newly seen wording to `variants`, then re-run `make clean-data`.
"""

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Question:
    number: int  # position in the program's question list, starting at 1
    section: str
    text: str  # canonical wording (the most common one in the data)
    variants: tuple[str, ...] = ()  # other wordings that count as this question
    prompt_in_text: bool = True  # False: the prompt never appears in scraped text (e.g. an upload)

    @property
    def wordings(self) -> tuple[str, ...]:
        return (self.text, *self.variants)


@dataclass(frozen=True)
class ProgramType:
    slug: str
    name: str
    slug_pattern: str  # regex matched against the program slug (the output folder name)
    questions: tuple[Question, ...]
    # Openings of modules that aren't questions to answer (e.g. instructions). A module starting
    # with one of these is skipped, and so is every module after it.
    stop_markers: tuple[str, ...] = field(default=())

    def question(self, number: int) -> Question:
        return self.questions[number - 1]


FYA = ProgramType(
    slug="fya",
    name="First Year Advising",
    slug_pattern=r"first-year-advising",
    questions=(
        Question(
            1, "About Me",
            "What are the three or so most important things you are looking for in your time at Oberlin? "
            "Are there specific things you hope to accomplish while at Oberlin?",
        ),
        Question(
            2, "About Me",
            "What topics, questions, or ideas most spark your interest and energize you? What aspects of "
            "these topics excite you the most, and why do you find yourself particularly curious about them?",
        ),
        Question(
            3, "About Me",
            "Please describe a challenging experience (in or out of class) you had in the past. Why was it "
            "challenging and what did you learn or how did you grow from the experience?",
            variants=(
                # Conservatory cohort
                "Please describe a challenging experience (in or out of class, musically or not) you had in "
                "the past. Why was it challenging and what did you learn or how did you grow from the experience?",
            ),
        ),
        Question(
            4, "About Me",
            "Describe how you like to spend your time outside of classes. What do you like about these "
            "activities and how have they been important to your growth and identity?",
            variants=(
                # Conservatory cohort
                "Describe how you like to spend your time outside of classes, practice, or rehearsals. What do "
                "you like about these activities and how have they been important to your growth and identity?",
            ),
        ),
        Question(
            5, "About Me",
            "What are two or three things that your academic advisor should know about you in order to best "
            "support you this semester? Among these things, you might want to include your current thinking "
            "about your long-term career goals.",
            variants=(
                # Wording in docs/use-cases-for-rag.md
                "What are two or three things that your advisor should know about you in order to best support "
                "you this semester? Among these things, you might want to include your current thinking about "
                "your long-term career goals.",
            ),
        ),
        Question(
            6, "About Me",
            "Please upload an essay, personal creative projects, community engagement projects, or any other "
            "creations that you are proud of. Next, describe why it is important to you.",
            prompt_in_text=False,  # only text around the uploaded file is scraped
        ),
        Question(
            7, "Term Objective",
            "What are some academic skills you want to develop further this semester, and why? (For example: "
            "writing, quantitative, public speaking, stepping outside of my academic comfort zone, speaking more "
            "in class or listening more actively, seeking out help, etc.)",
        ),
        Question(
            8, "Term Objective",
            "How else do you want to grow this semester, and what motivates you to want to grow in those ways? "
            "(For example: explore interests, hobbies, and passions outside of academics; engage with diverse "
            "perspectives; time management; make new friends; interact with new ideas; etc.)",
        ),
        Question(
            9, "Term Objective",
            "Reflecting on your responses to the previous questions in this portfolio, write three goals you’d "
            "like to work toward in your first semester at Oberlin.",
            variants=(
                "Reflecting on your responses to the previous questions in this portfolio, elaborate on three "
                "goals you’d like to work toward in your first semester at Oberlin.",
            ),
        ),
    ),
    stop_markers=(
        # Academic Planning module (instructions + class list), not part of the RAG question set
        "Please refer to the FYA Digital Portfolio resource page or your Engage dashboard for instructions "
        "on planning your first semester.",
        "For each class you listed in your plan, describe why you chose that class and why you want to take "
        "it next semester",
    ),
)

# Not checked against real data yet: no micro-internship program has been scraped. Verify the
# slug pattern and the wordings (and the NACE prompt's links) on the first scrape.
MICROINTERNSHIP = ProgramType(
    slug="microinternship",
    name="Micro Internships",
    slug_pattern=r"micro-?internship",
    questions=(
        Question(
            1, "Reflection",
            "About Me Bio: Write a personal bio that starts with who you are (personal, professional, and "
            "academic interests) and ends with a connection to this experience.",
        ),
        Question(
            2, "Reflection",
            "Identify the name of the organization(s) or business(s), location(s) and your position title or "
            "role(s).",
        ),
        Question(
            3, "Reflection",
            "Describe an important highlight from your experience. Why does this stand out to you?",
        ),
        Question(
            4, "Reflection",
            "Reflecting on NACE Career Competencies",
        ),
    ),
)

PROGRAM_TYPES = (FYA, MICROINTERNSHIP)


def detect_program_type(program_slug: str) -> ProgramType:
    matches = [t for t in PROGRAM_TYPES if re.search(t.slug_pattern, program_slug)]
    if len(matches) != 1:
        found = ", ".join(t.slug for t in matches) or "none"
        raise ValueError(
            f"Can't tell the program type of '{program_slug}' (matching types: {found}). "
            f"Add or fix a slug_pattern in rag/program_types.py."
        )
    return matches[0]
