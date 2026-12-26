"""Project term tables, agent-facing text and position-preserving submission restoration."""
import json
import re
from functools import wraps

from emt.consistency.inputs import memo, value_signature
from emt.database.translations import language_of
from emt.documents.term_table import effective_entries
from emt.errors import ToolError


def _pattern(words):
    return re.compile("|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))) if words else None


def glossary(store, language=None):
    language = language or language_of(store)
    return memo(store, ("translation_terms", language), lambda: Glossary(effective_entries(store, language)))


def presentation_terms(ctx):
    if ctx.harness["stage"] == "translate" and ctx.harness["data"].get("term_substitution", False):
        return glossary(ctx.store)
    return Glossary([])


class Glossary:
    @classmethod
    def from_receipt(cls, receipt):
        return cls(receipt.get("terms", []))

    def __init__(self, entries):
        self.entries = {e["source"]: e for e in entries}
        self.source = _pattern(self.entries)
        # Context may include prior translations and source quotations in the same field.
        self.aliases = {e["target"]: e["alias"] for e in entries}
        self.aliases.update({e["source"]: e["alias"] for e in entries})
        self.context = _pattern(self.aliases)
        # Bind both spellings to the entry, so a later table edit cannot reuse a code for a new meaning.
        self.spellings = {}
        self.canonical = {}
        for entry in entries:
            key = f"EMT-{value_signature(entry)[:16]}"
            shown, translated = f"⟦{key} {entry['alias']}⟧", f"⟦{key}⟧"
            self.spellings[entry["source"]] = (shown, translated)
            self.canonical[shown] = entry["source"]
            self.canonical[translated] = entry["target"]

    def display(self, text):
        return self.context.sub(lambda m: self.aliases[m[0]], text) if self.context else text

    def row(self, row, markers=None, vocabulary=None):
        """Match within each voice segment and recalculate offsets in the presented text."""
        if not self.source or not self.source.search(row["text"]):
            return row
        parts, segments = [], []
        offset = 0

        def replace(match):
            entry = self.entries[match[0]]
            if markers is None:
                return entry["alias"]
            shown, translated = self.spellings[match[0]]
            markers[translated] = entry["target"]
            if vocabulary is not None:
                vocabulary[shown] = translated
            return shown

        for segment in row.get("segments") or [{"start": 0, "end": len(row["text"])}]:
            part = self.source.sub(replace, row["text"][segment["start"]:segment["end"]])
            parts.append(part)
            if row.get("segments"):
                segments.append({**segment, "start": offset, "end": offset + len(part)})
            offset += len(part)
        result = {**row, "text": "".join(parts)}
        if segments:
            result["segments"] = segments
        return result


MARKER = re.compile(r"⟦EMT-[^⟦⟧\r\n]*⟧")


def positions(store, tid):
    def read():
        row = store.conn.execute("SELECT spans FROM term_positions WHERE text_id=?", (tid,)).fetchone()
        return json.loads(row[0]) if row else []
    return memo(store, ("term_positions", tid), read)


def record_positions(conn, tid, spans):
    if spans:
        conn.execute("INSERT INTO term_positions VALUES (?,?)", (tid, json.dumps(spans, ensure_ascii=False)))


def marked_view(store, record, terms, mappings):
    """Reuse the submitted positions, including when the same literal also occurs as ordinary prose."""
    if not terms.source:
        return record["body"]
    text, start, parts = record["body"], 0, []
    spans = positions(store, record["id"])
    if not spans and mappings:
        # A draft submitted before substitution was enabled has no recorded positions.
        return terms.display(text)
    for left, right, token in spans:
        parts.append(terms.display(text[start:left]))
        parts.append(token if mappings.get(token) == text[left:right] else terms.display(text[left:right]))
        start = right
    return "".join([*parts, terms.display(text[start:])])


def restore_text(text, expected, spans=None):
    shift = 0
    def replace(match):
        nonlocal shift
        target = expected.get(match[0])
        if target is None:
            return match[0]
        if spans is not None:
            start = match.start() + shift
            spans.append([start, start + len(target), match[0]])
            shift += len(target) - len(match[0])
        return target
    return MARKER.sub(replace, text)


def receipt_vocabulary(receipt):
    return Glossary.from_receipt(receipt).canonical


def restore(rows, receipt):
    """Translate a dispatched reply back into project text using only its private receipt."""
    mappings = receipt.get("substitutions", {})
    if not mappings:
        return rows, {}
    issued = receipt_vocabulary(receipt)
    restored, positions_by_row = [], {}
    for row in rows:
        target = row.get("target")
        expected = mappings.get(row["id"], {})
        if not isinstance(target, str):
            restored.append(row)  # ordinary submission validation reports the field error
            continue
        if (set(MARKER.findall(target)) & issued.keys()) - expected.keys():
            raise ToolError(f"{row['id']} 请使用本行用语对照中的译文写法")
        spans = []
        result = {**row, "target": restore_text(target, expected, spans)}
        if isinstance(row.get("note"), str):
            result["note"] = restore_text(row["note"], issued)
        if spans:
            positions_by_row[row["id"]] = spans
        restored.append(result)
    return restored, positions_by_row


def display_context(terms, value, field=None):
    if not terms.source:
        return value
    if isinstance(value, list):
        return [display_context(terms, item, field) for item in value]
    if isinstance(value, dict):
        row = "id" in value and "type" in value and "text" in value
        return {k: v if row and k == "text" else display_context(terms, v, k) for k, v in value.items()}
    # Row text gets its own pass for offset-aware matching.
    if isinstance(value, str) and field in {
        "source", "target", "body", "note", "summary", "title", "label", "risks", "resolution",
        "quote", "speaker_name", "aliases", "avoid", "literal", "variants", "concept",
        "own_translation", "confirmed_target", "reason", "text", "speaker", "speakers", "problems",
        "scope", "route", "routes", "condition", "match", "proposal",
    }:
        return terms.display(value)
    return value


def present_rows(terms, rows, mappings=None, vocabulary=None):
    result = []
    for row in rows:
        markers = {} if mappings is not None and row.get("translatable", True) else None
        result.append(terms.row(row, markers, vocabulary))
        if markers:
            mappings[row["id"]] = markers
    return result


def context_view(command):
    @wraps(command)
    def run(ctx, args):
        return display_context(presentation_terms(ctx), command(ctx, args))
    return run
