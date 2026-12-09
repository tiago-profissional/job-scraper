"""Deduz a área da vaga pelo título, quando a fonte não informa a categoria.

Os nomes são os mesmos de AREAS em sources/adzuna.py, mais "Segurança", que a
Adzuna não tem. O portal lista no filtro "Área" o que estiver no banco. Regras:
- vale o primeiro termo reconhecido no título, porque ele costuma começar pela
  função ("Vendedor de material de construção" é Vendas);
- termos genéricos ("atendente", "loja") só decidem se não houver outro;
- estágio, aprendiz e trainee vão para a área do título ("Estágio em TI" é
  Tecnologia) e só ficam em "Estágio" quando não der para saber;
- sem termo reconhecido, ou função sem área própria (manicure, detetive),
  fica "Outros".

Os padrões são comparados com o título sem acentos e em minúsculas, e cada
termo vale também no plural com "s".
"""

import html
import re
import unicodedata

UNKNOWN = "Outros"

_INTERNSHIP = r"estagios?|estagiari[oa]s?|aprendiz(es)?|trainees?"

# Funções e expressões que indicam a área por si só.
_SPECIFIC = {
    # Funções sem área própria: reconhecidas para um termo genérico não decidir.
    UNKNOWN: (
        r"manicure|pedicure|cabeleireir[oa]|barbeiro|esteticista|sobrancelha|"
        r"detetive|adestrador|banhista|tosador(a)?|dog ?walker|funerari[oa]|"
        r"(cuidador|passeador)(a)? de (caes|cachorros?|gatos?|pets?)"
    ),
    # "^seguranca" é a função; do trabalho, da informação e eletrônica têm regra própria.
    "Segurança": (
        r"vigilante|vigia|porteir[oa]|portaria|controlador(a)? de acesso|agente de seguranca|"
        r"seguranca patrimonial|^seguranca"
    ),
    "Saúde": (
        r"enfermeir[oa]|enfermagem|\benf\b|farmaceutic[oa]|auxiliar de farmacia|medic[oa]|"
        r"dentista|odontolog\w*|odonto|saude bucal|protetico|fisioterap\w*|nutricionista|nutricao|"
        r"psicolog[oa]|psicoterapeuta|psicanalista|terapeuta|fonoaudiolog\w*|biomedic[oa]|"
        r"radiolog\w*|patologia|laboratorio de analises|analises clinicas|"
        r"flebotomista|transfusionista|veterinari[oa]|socorrista|"
        r"instrumentador|massagista|personal trainer|educador(a)? fisic[oa]|cuidador(a)? de idosos?|"
        r"radioterapia|preparador(a)? fisico|maqueiro"
    ),
    "Educação": (
        r"professor(a|es)?|profesor(a)?|docente|pedagog[oa]|pedagogia|pedagogic[oa]|psicopedagog[oa]|"
        r"tutor(a)?|instrutor(a)?|reforco escolar|aula|monitor(a)? escolar|"
        r"auxiliar de (classe|creche|sala)|diretor(a)? escolar|educacional|educacionais|recreacao"
    ),
    "Tecnologia": (
        r"desenvolvedor(a)?|developer|programador(a)?|software|devops|front ?end|back ?end|"
        r"full ?stack|analista de (sistemas|dados|suporte|ti|infraestrutura|redes)|analista (de )?bi|"
        r"suporte (tecnico|de ti|n[123])|tecnico (de|em) (suporte|informatica|ti|redes)|"
        r"informatica|\bti\b|help ?desk|cientista de dados|data (analytics|science)|"
        r"engenheir[oa] de (software|dados)|seguranca da informacao|cyber|product owner|data center|hardware|auxiliar de sistemas"
    ),
    "Vendas": (
        r"vendedor(a|es)?|vendas?|televendas|pre vendas?|representante|"
        r"consultor(a)? (comercial|optic[oa]|de negocios)|"
        r"executiv[oa] (de )?(contas|vendas|comercial|negocios)|gerente de contas|"
        r"desenvolvedor(a)? de (mercado|negocios)|\bsdr\b|\bbdr\b|closer|social seller|"
        r"promotor(a)?|merchandising|propagandista|corretor(a)?( de seguros)?"
    ),
    "Atendimento": (
        r"telemarketing|tele ?atendimento|call ?center|\bsac\b|telefonista|agente receptiv[oa]|"
        r"atendimento ao cliente|relacionamento (com o )?cliente|relacionamento receptivo|"
        r"sucesso do cliente|customer success|experiencia do cliente|guest experience|"
        r"expert em interacao|contact center"
    ),
    "Varejo": (
        r"operador(a)? de (caixa|loja|cartoes|frios)|ope? de caixa|^caixa|repositor(a)?|reposicao|"
        r"empacotador(a)?|balconista|cartazista|frentista|"
        r"(gerente|subgerente|lider|supervisor(a)?|auxiliar|assistente|fiscal|orientador(a)?) "
        r"(de |da )?loja|atendente de loja|"
        r"(atendente|balconista) (de balcao )?(de )?(farmacia|drogaria|padaria|acougue|frios)|"
        r"prevencao (de |e )?perdas|auxiliar de caixa|frente de caixa|fiscal de (prevencao|caixa|salao)|"
        r"acougue|acougueiro|peixeiro|frios e congelados|(auxiliar|operador(a)?) de frios|adega|pereciveis|hortifruti|\bflv\b"
    ),
    "Hotelaria": (
        r"cozinh\w*|garcom|garconete|copeir[oa]|churrasqueir[oa]|assador(a)?|pizzaiol[oa]|"
        r"sus?c?himan|chef de|padeir[oa]|padaria|forneir[oa]|confeiteir[oa]|salgadeir[oa]|"
        r"saladeir[oa]|gastronomic[oa]|servicos de alimentacao|refeitorio|lanchonete|restaurante|"
        r"maitre|barman|bartender|cumim|camareir[oa]|governanta|mensageiro|"
        r"alimentos (e )?bebidas|hotelaria|confeitaria|hospedagem|minibar"
    ),
    "Limpeza": (
        r"limpeza|servicos gerais|\basg\b|faxineir[oa]|^(vaga (de )?)?diarista|domestic[oa]|"
        r"zelador(a)?|higienizacao|lavador(a)?|lavanderia|passador(a)?|passadeira|gari|"
        r"dedetizador(a)?|controlador(a)? de pragas|piscineiro|rouparia"
    ),
    "Logística": (
        r"motorista|caminhoneiro|motoboy|motociclista|entregador(a)?|auxiliar de entrega|frota|"
        r"estoquista|estoque|almoxarif\w*|conferente|expedicao|armazem|deposito|distribuicao|"
        r"recebimento|recebedor(a)?|separador(a)?|embalador(a)?|embalagem|inventariante|"
        r"empilhad\w*|carregadeira|carregador|carga e descarga|"
        r"(ajudante|auxiliar) de (carga|carregamento|movimentacao)|logistic[oa]|suprimentos|"
        r"despachante|camara fria"
    ),
    "Manutenção": (
        r"mecanic[oa]|eletromecanic[oa]|manutencao|eletricista|refrigeracao|climatizacao|"
        r"ar condicionado|instalador(a)?|instalacao|jardineir[oa]|marido de aluguel|borracheiro|"
        r"funileiro|preparador(a)? de veiculos|antenista|funilaria|tecnico (de|em) eletrica|seguranca eletronica|cftv|"
        r"(tecnico (de|em) )?(eletronica|telecomunicacoes|telecomunicacao|telecom)|"
        r"tecnico (de|em) (celular|fibra|elevadores)"
    ),
    "Construção": (
        r"pedreir[oa]|servente (de )?(pedreiro|obras?)|obra|construtor|construcao civil|"
        r"pintor(a)?|gesseiro|carpinteiro|encanador|bombeiro hidraulico|armador|azulejista|"
        r"serralheiro|vidraceiro|telhador|telhado|isolamentos|cerca|pavimento|pavimentacao|"
        r"montador(a)? de formas|edificacoes|terraplanagem|concreto|marteleiro"
    ),
    "Indústria": (
        r"producao|\bpcp\b|fabrica|operador(a)? industrial|operador(a)? de maquina|"
        r"operador(a)? de forno|extrusora|silos|montagem|montador(a)?|soldador(a)?|torneiro|"
        r"caldeireiro|macariqueiro|serrador|marceneiro|tapeceiro|costureir[oa]|modelagem|"
        r"artifice|serigrafi\w*|prensa|corte mdf|costura|manufatura"
    ),
    "Engenharia": (
        r"engenheir[oa]|engenharia|arquitet[oa]|projetista|topograf[oa]|eletrotecnic[oa]|"
        r"automacao|topografia|seguranca (do |no )?trabalho|\btst\b|meio ambiente|ambiental"
    ),
    "Finanças": (
        r"financeir[oa]|financas|contabil|contabeis|contador(a)?|contabilidade|controller|"
        r"controladoria|auditor(a)?|tesouraria|faturamento|cobranca|contas a (pagar|receber)|"
        r"(analista|assistente|auxiliar|coordenador(a)?) fiscal|tributari[oa]|micro ?credito|"
        r"analista de credito|auditoria"
    ),
    "Administrativo": (
        r"administrativ[oa]|admistrativ[oa]|administracao|administrador(a)?|escritorio|secretari[oa]|"
        r"comprador(a)?|compras|back ?office|faturista|arquivista|arquivo|cadastro|digitador(a)?"
    ),
    "RH": (
        r"recursos humanos|\brh\b|departamento pessoal|depto pessoal|setor pessoal|\bdp\b|"
        r"gente (e )?gestao|gestao de pessoas|talent acquisition|recrutador(a)?|recrutamento e selecao|"
        r"(analista|assistente|auxiliar) de (pessoal|recrutamento|selecao|r s|gente)"
    ),
    "Marketing": (
        r"marketing|social media|midias? sociais|publicidade|publicitari[oa]|comunicacao|"
        r"comunicador(a)?|jornalis\w*|trafego pago|gestor(a)? de trafego|copywriter|redator(a)?|midias digitais|reporter|analista de sem"
    ),
    "Design": (
        r"designer|design grafico|fotograf[oa]|fotografia|editor(a)? de (video|midia|imagem)|"
        r"videomaker|filmmaker|audiovisual|decorador(a)?"
    ),
    "Jurídico": r"advogad[oa]|juridic[oa]|paralegal|direito",
    "Imobiliário": r"corretor(a)? de imoveis|imobiliari[oa]|imoveis",
    "Social": (
        r"assistente social|servico social|educador(a)? social|baba|"
        r"cuidador(a)?( infantil| de criancas?)"
    ),
    "Qualidade": r"qualidade|quality|quimic[oa]",
    "Energia": r"energia solar|montador(a)? fotovoltaic[oa]|fotovoltaic[oa]|petroleo|oleo e gas",
    "Turismo": r"turismo|agente de viagens|guia turistico",
    "Consultoria": r"consultoria",
}

# Só decidem quando nenhum termo específico aparece.
_GENERIC = {
    "Atendimento": r"atendente|atendende|atendimento|recepcionista|recepcao",
    "Varejo": r"loja|supermercado|atacad\w*|varejo",
    "Vendas": r"comercial|negocios",
    "Hotelaria": r"hotel|pousada|resort",
    "Saúde": r"hospital\w*|clinica|consultorio|saude",
    "Educação": r"escola|colegio",
    "Turismo": r"aeroporto",
}

# Título de estágio costuma trazer o curso, e não a função.
_COURSES = {
    # Nome de conselho profissional é a instituição, não o curso.
    UNKNOWN: r"conselho (regional|federal) de \w+",
    "Saúde": r"farmacia|psicologia|avaliacao psicologica|biomedicina|educacao fisica",
    "RH": r"psicologia organizacional",
    "Tecnologia": (
        r"tecnologia(?! em\b)|tecnologia da informacao|sistemas? de informacao|"
        r"ciencias? da computacao|desenvolvimento de sistemas|business intelligence|power bi|"
        r"\bt i\b|dados"
    ),
    "Finanças": r"economia|ciencias economicas|fiscal|pagamentos",
    "Marketing": r"marketink|assessoria de imprensa|criador(es)? de conteudos?",
    "Design": r"design|edicao de imagem",
    "Atendimento": r"customer experience",
    "Varejo": r"servicos? de supermercado",
    "Hotelaria": r"gastronomia",
    "Educação": r"educacao|letras",
}

# Em título de estágio, nome de empresa ou de local ("Aprendiz Atacadão",
# "Estágio Hospital X", "CL Consultoria") não diz o que a pessoa vai fazer.
_INTERNSHIP_GENERIC = {
    "Atendimento": _GENERIC["Atendimento"],
    "Varejo": r"loja|varejo",
    "Vendas": _GENERIC["Vendas"],
    "Saúde": r"saude",
}

# "(a)", segmento da empresa e etiquetas de setor, como "[Distribuição]".
_ASIDES = re.compile(r"\(([^)]*)\)|\[([^\]]*)\]")


def _compile(rules: dict[str, str]) -> list[tuple[str, re.Pattern]]:
    return [(area, re.compile(rf"\b(?:{pattern})s?\b")) for area, pattern in rules.items()]


_INTERNSHIP_RE = re.compile(rf"\b(?:{_INTERNSHIP})\b")
_TIERS = (_compile(_SPECIFIC), _compile(_GENERIC))
_INTERNSHIP_TIERS = (
    _compile({area: rule for area, rule in _SPECIFIC.items() if area != "Consultoria"})
    + _compile(_COURSES),
    _compile(_INTERNSHIP_GENERIC),
)


def _plain(title: str) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", title))
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _match(text: str, tiers: tuple) -> str | None:
    for rules in tiers:
        found = []
        for order, (area, pattern) in enumerate(rules):
            match = pattern.search(text)
            if match:
                # primeiro no título; no empate, a expressão mais longa
                found.append((match.start(), -len(match.group()), order, area))
        if found:
            return min(found)[3]
    return None


def area_from_title(title: str | None) -> str:
    title = title or ""
    internship = _INTERNSHIP_RE.search(_plain(title)) is not None
    tiers = _INTERNSHIP_TIERS if internship else _TIERS
    # O que está entre parênteses ou colchetes só vale se o resto não disser nada.
    outside = _ASIDES.sub(" ", title)
    inside = " ".join(a or b for a, b in _ASIDES.findall(title))
    area = _match(_plain(outside), tiers) or _match(_plain(inside), tiers) or UNKNOWN
    return "Estágio" if internship and area == UNKNOWN else area
