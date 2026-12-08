"""Decide pelo título se uma vaga é de tecnologia.

Só o título é analisado: descrições de vagas de outras áreas também citam
"sistemas", "software" e "tecnologia".
"""
import re
import unicodedata

# Trechos que parecem de tecnologia, mas não são. Saem do título antes da busca.
_FALSE_FRIENDS = re.compile(
    r"\bdesenvolvedor\w* (?:de |em )?(?:mercado|negocios?|vendas|embalagens?"
    r"|produtos?(?! digita)|canais|franquias?|parceiros?|clientes|talentos|pessoas"
    r"|moldes|formulas?|receitas?|rotas|fornecedores|comercial|imobiliari\w+)\b"
    r"|\bprogramador\w* (?:de |e controlador de |em )?(?:producao|manutencao|pcp"
    r"|logistica|transportes?|rotas|cargas?|obras|materiais|frota|eventos|cnc"
    r"|torno|corte|visual|maquinas?|servicos|entregas)\b"
    r"|\bredes sociais\b"
)

# Cargos de venda continuam fora mesmo quando o produto é software.
_SALES_ROLES = re.compile(
    r"\b(?:vendedor\w*|promotor\w*|sdr|bdr"
    r"|(?:executiv\w+|consultor\w*) (?:de )?(?:vendas|contas|novos negocios))\b"
)

_ROLE = (
    r"(?:analista|assistente|auxiliar|tecnic\w+|estagi\w+|especialista|consultor\w*"
    r"|coordenador\w*|gerente|engenheir\w+|arquitet\w+|cientista|administrador\w*)"
)
# Nível opcional entre o cargo e a área: "analista junior de dados"
_LEVEL = r"(?: (?:junior|jr|pleno|pl|senior|sr|i|ii|iii))?"

_TECH = re.compile(
    "|".join(
        (
            # desenvolvimento
            r"\bdesenvolvedor(?:a|es)?\b",
            r"\bdeveloper\b",
            r"\bprogramador(?:a|es)?\b",
            r"\bdesenvolvimento (?:de )?(?:software|sistemas|aplicativos|aplicacoes|jogos|web|mobile)\b",
            r"\bsoftware\b",
            r"\b(?:full|front|back)[ -]?end\b|\bfull[ -]?stack\b",
            r"\b(?:java|javascript|typescript|python|php|react|angular|android|ios|kotlin|flutter|delphi|abap|cobol|sql)\b",
            r"\bnode(?:\.?js)?\b",
            r"(?<!\w)(?:\.net|dotnet)\b|(?<!\w)c#",
            r"\b(?:servicenow|salesforce|mulesoft|wordpress|rpa)\b",
            # TI, infraestrutura e segurança
            r"\bti\b|\bt\.i\.?(?!\w)|\btecnologia da informacao\b|\binformatica\b",
            r"\b(?:devops|devsecops|sre|dba|cloud)\b",
            rf"\b{_ROLE}{_LEVEL} (?:de |em )?(?:sistemas|redes|suporte|tecnologia(?! de alimentos))\b",
            r"\bbanco de dados\b",
            r"\bseguranca da informacao\b|\bciberseguranca\b|\bcyber(?: ?security)?\b",
            r"\bsistemas? de informacao\b|\bciencia da computacao\b",
            r"\bestagi\w+ ?[|–-] ?tecnologia\b",
            # dados e IA
            rf"\b{_ROLE}{_LEVEL} (?:de |em )?(?:dados|bi|ia)\b",
            r"\bbusiness intelligence\b|\binteligencia artificial\b|\bmachine learning\b",
            # produto, design e qualidade de software
            r"\b(?:qa|ux|ui)\b|\b(?:analista|engenheir\w+) (?:de )?testes\b",
            r"\bweb ?designer\b",
            r"\b(?:product owner|scrum master|tech lead|analista de requisitos)\b",
            r"\btechnical (?:project|product) manager\b",
        )
    )
)


def _simplify(title: str) -> str:
    decomposed = unicodedata.normalize("NFKD", title.casefold())
    text = "".join(c for c in decomposed if not unicodedata.combining(c))
    text = re.sub(r"\((?:a|o|as|os)\)", "", text)  # "desenvolvedor(a)"
    return " ".join(text.split())


def is_tech_title(title: str | None) -> bool:
    text = _simplify(title or "")
    if _SALES_ROLES.search(text):
        return False
    return bool(_TECH.search(_FALSE_FRIENDS.sub(" ", text)))
