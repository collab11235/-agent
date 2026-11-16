"""Read-only transcript parsing. Model classifications can only refer to original turns."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
import re
import unicodedata

from models.interview import (
    MAX_INTERVIEW_EXCHANGES,
    ImportedInterviewExchange,
    InterviewImportModelOutput,
    InterviewImportPreview,
    TranscriptTurnType,
)
from models.schemas import EvaluationResult


INTERVIEWER = r"(?:面试官(?:\s*[A-Z0-9]+)?|招聘官|技术面试官|HR|interviewer(?:\s*[A-Z0-9]+)?)"
CANDIDATE = r"(?:候选人(?:\s*[A-Z0-9]+)?|应聘者|受访者|面试者|candidate(?:\s*[A-Z0-9]+)?|interviewee)"
KNOWN_ROLE = re.compile(rf"{INTERVIEWER}|{CANDIDATE}", re.IGNORECASE)
TIME = r"\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?"
MARKER = re.compile(
    rf"^\s*(?:\[\s*{TIME}\s*\]\s*|{TIME}\s+)?"
    rf"[\[【]?(?P<speaker>{INTERVIEWER}|{CANDIDATE}|[^：:\[\]【】\n]{{1,18}}?)[\]】]?\s*[：:]\s*"
    r"(?P<speech>.*)$", re.IGNORECASE,
)
BRACKETED_MARKER = re.compile(
    rf"^\s*(?:\[\s*{TIME}\s*\]\s*|{TIME}\s+)?"
    r"[\[【](?P<speaker>[^\[\]【】]+)[\]】]\s*(?P<speech>.*)$",
)
ASK = re.compile(
    r"^(?:请(?:你|您)?(?:介绍|说说|谈谈|解释|举例|描述|讲讲|说明)|能否|可否|能不能|"
    r"(?:你|您)?(?:如何|为什么|怎么|怎样)|(?:how|why|what|when|where|who|which|"
    r"could you|can you|please describe|please explain)\b)", re.IGNORECASE,
)
ASK_END = re.compile(r"(?:吗|什么|为何|怎么办|怎么样|为什么|哪(?:个|些|里))\s*[。.]?$")


@dataclass(frozen=True)
class TranscriptTurn:
    start: int
    end: int
    speaker: str
    speech: str
    type: TranscriptTurnType


def _match_key(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold().rstrip("?!.。")


def report_questions(analysis: EvaluationResult) -> dict[str, set[str]]:
    matches = defaultdict(set)
    for prefix, questions in (("personal", analysis.report.questions if analysis.report else []),
                              ("common", analysis.common_questions)):
        for index, item in enumerate(questions):
            for question in [item.question, item.follow_up, *(row.question for row in item.follow_ups)]:
                key = _match_key(question)
                if key:
                    matches[key].add(f"{prefix}-{index}")
    return dict(matches)


def transcript_turns(lines: list[str], matches: dict[str, set[str]]) -> list[TranscriptTurn]:
    turns = []
    start = 0
    speaker = ""
    speech: list[str] = []

    def flush() -> None:
        if not speech:
            return
        words = "\n".join(speech).strip()
        kind: TranscriptTurnType = "unknown"
        asks = words.endswith(("?", "？")) or bool(ASK.match(words) or ASK_END.search(words))
        if re.fullmatch(INTERVIEWER, speaker, re.IGNORECASE) and words:
            kind = "interviewer_question" if asks or _match_key(words) in matches else "interviewer"
        elif re.fullmatch(CANDIDATE, speaker, re.IGNORECASE) and words:
            kind = "candidate_question" if asks else "candidate"
        turns.append(TranscriptTurn(start, start + len(speech) - 1, speaker, words, kind))
        speech.clear()

    for index, line in enumerate(lines):
        if not line.strip():
            flush()
            speaker = ""
            continue
        marker = MARKER.match(line) or BRACKETED_MARKER.match(line)
        if marker:
            flush()
            start = index
            speaker = marker["speaker"].strip()
            speech.append(marker["speech"])
            if not KNOWN_ROLE.fullmatch(speaker):
                flush()
                speaker = ""
        elif speaker:
            speech.append(line)
        else:
            start = index
            speech.append(line)
            flush()
    flush()
    return turns


def model_turn_data(turns: list[TranscriptTurn]) -> list[dict]:
    return [{"index": index, **asdict(turn)} for index, turn in enumerate(turns)]


def apply_classifications(
    turns: list[TranscriptTurn], output: InterviewImportModelOutput,
) -> list[TranscriptTurn]:
    counts = Counter(turn.index for turn in output.turns)
    classified = list(turns)
    for turn in output.turns:
        if turn.index < len(turns) and counts[turn.index] == 1 and turns[turn.index].type == "unknown":
            classified[turn.index] = replace(turns[turn.index], type=turn.type)
    return classified


def assemble_preview(
    lines: list[str], turns: list[TranscriptTurn], matches: dict[str, set[str]],
    fixed_exchanges: tuple[ImportedInterviewExchange, ...] = (),
) -> InterviewImportPreview:
    exchanges = []
    unresolved = []
    question = None
    replies: list[TranscriptTurn] = []
    fixed_by_start = {row.start_line - 1: row for row in fixed_exchanges}
    available_slots = MAX_INTERVIEW_EXCHANGES - len(fixed_exchanges)
    fixed_end = -1

    def original(first: TranscriptTurn, last: TranscriptTurn) -> str:
        return "\n".join(lines[first.start:last.end + 1])

    def flush() -> None:
        nonlocal available_slots
        if question is None:
            return
        last = replies[-1] if replies else question
        source_text = original(question, last)
        answer = "\n".join(reply.speech for reply in replies)
        if (not question.speech or not answer or not available_slots
                or len(question.speech) > 500 or len(answer) > 3000):
            unresolved.append(source_text)
            return
        kind = "interviewer" if question.type == "interviewer_question" else "candidate"
        keys = matches.get(_match_key(question.speech), set()) if kind == "interviewer" else set()
        available_slots -= 1
        exchanges.append(ImportedInterviewExchange(
            kind=kind, question=question.speech, answer=answer,
            matched_question=next(iter(keys)) if len(keys) == 1 else None,
            source=f"转写第 {question.start + 1}–{last.end + 1} 行", source_text=source_text,
            start_line=question.start + 1, end_line=last.end + 1,
        ))

    for turn in turns:
        if turn.start <= fixed_end:
            continue
        fixed = fixed_by_start.get(turn.start)
        if fixed:
            flush()
            question = None
            replies.clear()
            exchanges.append(fixed)
            fixed_end = fixed.end_line - 1
            continue
        if question and ((question.type == "interviewer_question" and turn.type == "candidate")
                         or (question.type == "candidate_question" and turn.type == "interviewer")):
            replies.append(turn)
            continue
        flush()
        replies.clear()
        if turn.type.endswith("_question"):
            question = turn
        else:
            question = None
            unresolved.append(original(turn, turn))
    flush()
    return InterviewImportPreview(exchanges=exchanges, unresolved=unresolved)
