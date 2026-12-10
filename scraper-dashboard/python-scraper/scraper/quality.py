"""Score de qualidade da vaga (0 a 100) e a decisão de publicar, revisar ou rejeitar.

    75 ou mais  -> publica
    50 a 74     -> vai para revisão (quarentena `quality_review`)
    abaixo de 50 -> rejeita

O score só olha o que está na vaga normalizada; não faz requisição nenhuma.
"""
from dataclasses import dataclass, field

PUBLISH_MIN = 75
REVIEW_MIN = 50

PUBLISH = "publish"
REVIEW = "review"
REJECT = "reject"

# Pontos máximos por critério (somam 100)
POINTS = {
    "title": 10,
    "company": 15,
    "description": 25,
    "location": 20,
    "source_url": 10,
    "apply_url": 5,
    "published_at": 5,
    "attributes": 10,
}


# Peso de cada atributo opcional (soma 10); a maioria das fontes informa só o modelo de trabalho
ATTRIBUTE_POINTS = {"work_mode": 5, "seniority": 3, "employment_type": 1, "category": 1}


@dataclass
class QualityScore:
    score: int
    missing: list[str] = field(default_factory=list)  # critérios que não pontuaram por completo

    @property
    def decision(self) -> str:
        return decide(self.score)

    def summary(self) -> str:
        return f"score {self.score}" + (f" (faltou: {', '.join(self.missing)})" if self.missing else "")


def decide(score: int) -> str:
    if score >= PUBLISH_MIN:
        return PUBLISH
    if score >= REVIEW_MIN:
        return REVIEW
    return REJECT


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


def score_job(job) -> QualityScore:
    points, missing = 0, []

    def award(criterion: str, earned: int) -> None:
        nonlocal points
        points += earned
        if earned < POINTS[criterion]:
            missing.append(criterion)

    title = _text(job.title)
    award("title", POINTS["title"] if len(title) >= 8 else (5 if len(title) >= 3 else 0))

    award("company", POINTS["company"] if len(_text(job.company)) >= 2 else 0)

    length = len(_text(job.description))
    award("description", 25 if length >= 300 else 18 if length >= 150 else 10 if length >= 80 else 0)

    has_city, has_state = bool(_text(job.city)), bool(_text(job.state))
    work_mode = getattr(getattr(job, "work_mode", None), "value", None)
    if has_city and has_state:
        location = 20
    elif has_city or has_state:
        location = 16
    elif _text(getattr(job, "location", None)) or work_mode == "remote":
        location = 14  # só o texto da fonte ("Brasil") ou vaga remota
    else:
        location = 0
    award("location", location)

    url = _text(job.source_url)
    award("source_url", 10 if url.lower().startswith("https://") else 6 if url.lower().startswith("http://") else 0)
    award("apply_url", 5 if _text(job.apply_url) else 0)
    award("published_at", 5 if getattr(job, "published_at", None) else 0)

    attributes = sum(
        weight for name, weight in ATTRIBUTE_POINTS.items() if getattr(job, name, None)
    )
    award("attributes", attributes)

    return QualityScore(score=min(points, 100), missing=missing)
