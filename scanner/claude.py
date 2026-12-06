"""The single place that talks to the Claude API — and the cost brake in front of it.

Every stage asks here; none calls out on its own. That is the whole point: the
budget check lives at exactly one door, so it cannot be forgotten at a second
one (ADR-0005, project rule 1 in CLAUDE.md).

Two properties matter more than anything else in this file:

1. **A conservative reserve is checked BEFORE the request goes out**, not
   after. It includes the requested output, the serialized input and the
   configured server-tool limits. Calls that no longer fit stop at the door.
2. **The API key is fetched only after the budget check passes.** That ordering
   is deliberate: it makes the brake testable without any credentials at all,
   which is exactly what the acceptance check for step 2 does.

No model identifier appears in this file. They live in config/modelle.yaml with
a date, because they age.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

# The API bills per million tokens; the config carries prices in that unit.
PER_MILLION = 1_000_000


class BudgetUeberschritten(RuntimeError):
    """Raised before a call when the run would exceed its cost ceiling."""


class KonfigurationsFehler(RuntimeError):
    """Raised when config is missing, malformed, or names an unknown role."""


class SchluesselFehlt(RuntimeError):
    """Raised when the API key cannot be read from the macOS keychain."""


class ServerToolFortsetzungUeberschritten(RuntimeError):
    """Raised when a paused server-tool call exceeds its configured limit."""


class ClaudeAufrufFehler(RuntimeError):
    """Sanitised provider failure after the SDK's own retries are exhausted.

    The original provider message can contain request data.  It deliberately
    remains available only through exception chaining and is never copied into
    this public error or the operational ledger.
    """

    def __init__(
        self,
        *,
        fehlerklasse: str,
        status_code: int | None,
        request_id: str | None,
        retryable: bool,
        unzugaengliche_domains: tuple[str, ...] = (),
        kurzmeldung: str,
    ) -> None:
        super().__init__(kurzmeldung)
        self.fehlerklasse = fehlerklasse
        self.status_code = status_code
        self.request_id = request_id
        self.retryable = retryable
        self.unzugaengliche_domains = unzugaengliche_domains
        self.kurzmeldung = kurzmeldung


_DOMAIN = re.compile(
    r"(?<![A-Za-z0-9-])(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
    r"[A-Za-z]{2,63}(?![A-Za-z0-9-])"
)


def _provider_error_typ(fehler: Any) -> str | None:
    """Read Anthropic's documented error type without copying its message."""
    body = getattr(fehler, "body", None)
    if not isinstance(body, dict):
        return None
    error = body.get("error")
    if isinstance(error, dict) and isinstance(error.get("type"), str):
        return error["type"]
    return str(body["type"]) if isinstance(body.get("type"), str) else None


def _provider_error_message(fehler: Any) -> str:
    """Use a provider message only as private input to the narrow domain parser."""
    body = getattr(fehler, "body", None)
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return error["message"]
        if isinstance(body.get("message"), str):
            return body["message"]
    return ""


def _domains_aus_fehler(fehler: Any, erlaubte_domains: list[str] | None) -> tuple[str, ...]:
    """Accept inaccessible domains only when the 400 names request allowlist members."""
    nachricht = _provider_error_message(fehler)
    if "domains are not accessible" not in nachricht.lower():
        return ()
    erlaubte = {
        domain.lower()
        for domain in (erlaubte_domains or [])
        if domain.isascii() and _DOMAIN.fullmatch(domain)
    }
    return tuple(sorted({d.lower() for d in _DOMAIN.findall(nachricht) if d.lower() in erlaubte}))


def _typisiere_anthropic_fehler(
    fehler: Exception, erlaubte_domains: list[str] | None
) -> ClaudeAufrufFehler | None:
    """Map public Anthropic SDK fields to a safe, stable operational error."""
    import anthropic

    if isinstance(fehler, anthropic.APIConnectionError):
        return ClaudeAufrufFehler(
            fehlerklasse="provider_transient_exhausted",
            status_code=None,
            request_id=None,
            retryable=True,
            kurzmeldung="Anthropic ist nach den konfigurierten Wiederholungen nicht erreichbar.",
        )
    if not isinstance(fehler, anthropic.APIStatusError):
        return None

    status = int(fehler.status_code)
    request_id = getattr(fehler, "request_id", None)
    request_id = str(request_id)[:200] if request_id else None
    error_typ = _provider_error_typ(fehler)
    typ_hinweis = f" ({error_typ})" if error_typ else ""

    if status == 400:
        domains = _domains_aus_fehler(fehler, erlaubte_domains)
        if domains:
            return ClaudeAufrufFehler(
                fehlerklasse="source_domain_inaccessible",
                status_code=status,
                request_id=request_id,
                retryable=False,
                unzugaengliche_domains=domains,
                kurzmeldung=(
                    "Anthropic kann folgende freigegebene Quellen-Domains nicht abrufen: "
                    + ", ".join(domains)
                    + "."
                ),
            )
        # An empty prepaid balance arrives as 400 invalid_request_error, not as
        # 402 -- observed 06.10.2026. Classified as a malformed request it read
        # "HTTP 400" in the log and sent the search for the cause the wrong way.
        if "credit balance" in _provider_error_message(fehler).lower():
            return ClaudeAufrufFehler(
                fehlerklasse="billing_fatal",
                status_code=status,
                request_id=request_id,
                retryable=False,
                kurzmeldung=(
                    "Das API-Guthaben ist aufgebraucht. Bitte in der Anthropic-Konsole "
                    "unter Plans & Billing aufladen."
                ),
            )
        fehlerklasse = "request_permanent"
        retryable = False
    elif status in {401, 403}:
        fehlerklasse = "auth_fatal"
        retryable = False
    elif status == 402:
        fehlerklasse = "billing_fatal"
        retryable = False
    elif status == 429 or status == 529 or 500 <= status <= 599:
        fehlerklasse = "provider_transient_exhausted"
        retryable = True
    elif 400 <= status <= 499:
        fehlerklasse = "request_permanent"
        retryable = False
    else:
        fehlerklasse = "unknown_provider_error"
        retryable = False

    return ClaudeAufrufFehler(
        fehlerklasse=fehlerklasse,
        status_code=status,
        request_id=request_id,
        retryable=retryable,
        kurzmeldung=f"Anthropic-Aufruf fehlgeschlagen: HTTP {status}{typ_hinweis}.",
    )


@dataclass(frozen=True)
class Kosten:
    """Cost of a single call, broken down so the report can show where it went."""

    eingabe_usd: float
    ausgabe_usd: float
    cache_lesen_usd: float
    cache_schreiben_usd: float
    websuche_usd: float

    @property
    def gesamt_usd(self) -> float:
        return (
            self.eingabe_usd
            + self.ausgabe_usd
            + self.cache_lesen_usd
            + self.cache_schreiben_usd
            + self.websuche_usd
        )


def lade_yaml(name: str, config_dir: Path | None = None) -> dict[str, Any]:
    pfad = (config_dir or CONFIG_DIR) / name
    if not pfad.exists():
        raise KonfigurationsFehler(f"Konfigurationsdatei fehlt: {pfad}")
    daten = yaml.safe_load(pfad.read_text(encoding="utf-8"))
    if not isinstance(daten, dict):
        raise KonfigurationsFehler(f"Konfigurationsdatei ist kein Objekt: {pfad}")
    return daten


def _feld(usage: Any, name: str, default: int = 0) -> int:
    """Read a usage field whether the SDK hands back an object or a dict."""
    if usage is None:
        return default
    if isinstance(usage, dict):
        wert = usage.get(name, default)
    else:
        wert = getattr(usage, name, default)
    return int(wert) if wert is not None else default


def _suchanfragen(usage: Any) -> int:
    """Number of billed web searches, nested under server_tool_use."""
    if usage is None:
        return 0
    block = (
        usage.get("server_tool_use")
        if isinstance(usage, dict)
        else getattr(usage, "server_tool_use", None)
    )
    return _feld(block, "web_search_requests", 0)


def kosten_aus_usage(usage: Any, rolle_cfg: dict[str, Any], modelle: dict[str, Any]) -> Kosten:
    """Turn the API's usage report into US dollars.

    Deliberately covers all four token kinds. Counting only input and output
    would understate a cached run and let the brake release too late.
    """
    preis_ein = float(rolle_cfg["preis_eingabe"])
    preis_aus = float(rolle_cfg["preis_ausgabe"])
    faktor_lesen = float(modelle.get("cache_read_faktor", 0.1))
    faktor_schreiben = float(modelle.get("cache_write_faktor", 1.25))
    je_suche = float(modelle.get("websuche_usd_je_suche", 0.01))

    return Kosten(
        eingabe_usd=_feld(usage, "input_tokens") / PER_MILLION * preis_ein,
        ausgabe_usd=_feld(usage, "output_tokens") / PER_MILLION * preis_aus,
        cache_lesen_usd=(
            _feld(usage, "cache_read_input_tokens") / PER_MILLION * preis_ein * faktor_lesen
        ),
        cache_schreiben_usd=(
            _feld(usage, "cache_creation_input_tokens") / PER_MILLION * preis_ein * faktor_schreiben
        ),
        websuche_usd=_suchanfragen(usage) * je_suche,
    )


def _maximale_text_token(*werte: Any) -> int:
    """Conservative token ceiling for locally known request values.

    A token cannot contain more information than its UTF-8 representation.
    Counting one token per byte therefore deliberately overestimates ordinary
    German and English prompts without requiring a model-specific tokenizer.
    JSON serialization also includes field names and punctuation that the API
    receives around schemas and tool definitions.
    """
    serialisiert = json.dumps(werte, ensure_ascii=False, sort_keys=True, default=str)
    return max(1, len(serialisiert.encode("utf-8")))


def api_schluessel(keychain_cfg: dict[str, str]) -> str:
    """Read the key from the macOS keychain. Never from a file, never from git.

    An environment variable wins if set, so a throwaway test key can be used
    without touching the keychain — but the keychain stays the documented path.
    """
    aus_umgebung = os.environ.get("ANTHROPIC_API_KEY")
    if aus_umgebung:
        return aus_umgebung

    security = shutil.which("security")
    if security is None:
        raise SchluesselFehlt(
            "Das macOS-Kommando 'security' wurde nicht gefunden. "
            "Ausserhalb von macOS bitte ANTHROPIC_API_KEY setzen."
        )
    try:
        ergebnis = subprocess.run(
            [
                security,
                "find-generic-password",
                "-a",
                keychain_cfg["account"],
                "-s",
                keychain_cfg["service"],
                "-w",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError as fehler:
        raise SchluesselFehlt(
            "Kein API-Schluessel in der Keychain gefunden. Einmalig anlegen mit:\n"
            f'  security add-generic-password -a "{keychain_cfg["account"]}" '
            f'-s "{keychain_cfg["service"]}" -w'
        ) from fehler
    return ergebnis.stdout.strip()


class ClaudeAdapter:
    """Cost-guarded access to the API. One instance per run."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        run_id: int,
        config_dir: Path | None = None,
    ) -> None:
        self.conn = conn
        self.run_id = run_id
        self.modelle = lade_yaml("modelle.yaml", config_dir)
        self.lauf = lade_yaml("lauf.yaml", config_dir)
        self.max_kosten = float(self.lauf["max_kosten_usd"])
        self._client: Any | None = None  # created lazily, after the budget check

    # ---------------------------------------------------------------- budget

    def verbrauchte_kosten(self) -> float:
        zeile = self.conn.execute(
            "SELECT kosten_usd FROM runs WHERE id = ?", (self.run_id,)
        ).fetchone()
        if zeile is None:
            raise KonfigurationsFehler(f"Kein Lauf mit der Nummer {self.run_id} in der Datenbank.")
        return float(zeile[0] or 0.0)

    def pruefe_budget(self, reserve_usd: float = 0.0) -> None:
        """Raise before a call when its conservative reserve no longer fits."""
        verbraucht = self.verbrauchte_kosten()
        erwartet = verbraucht + reserve_usd
        if erwartet > self.max_kosten:
            rest = max(0.0, self.max_kosten - verbraucht)
            self.conn.execute(
                "UPDATE runs SET abbruchgrund = ? WHERE id = ?",
                (
                    f"Kostenreserve reicht nicht: {verbraucht:.4f} USD verbraucht, "
                    f"{reserve_usd:.4f} USD fuer den naechsten Aufruf reserviert, "
                    f"{self.max_kosten:.2f} USD Obergrenze.",
                    self.run_id,
                ),
            )
            self.conn.commit()
            raise BudgetUeberschritten(
                f"Lauf {self.run_id}: noch {rest:.4f} USD verfuegbar, der naechste "
                f"Aufruf benoetigt konservativ {reserve_usd:.4f} USD. "
                "Abbruch vor Schluesselzugriff und API-Aufruf."
            )

    def schaetze_kostenreserve(
        self,
        rolle_cfg: dict[str, Any],
        anfrage: dict[str, Any],
        *,
        mit_websuche: bool,
        max_tokens: int,
        max_suchen: int | None = None,
        max_abrufe: int | None = None,
    ) -> Kosten:
        """Return a deliberately high pre-call reserve in USD.

        Besides the locally serialized request, a server-tool round can feed
        search results and fetched page text back into the model. The API
        exposes no tokenizer-independent preflight usage figure, so each
        configured search and fetch receives the same upper token allowance as
        a fetched page. This is intentionally stricter than typical usage.
        """
        preis_ein = float(rolle_cfg["preis_eingabe"])
        preis_aus = float(rolle_cfg["preis_ausgabe"])
        input_tokens = _maximale_text_token(anfrage)
        websuche_usd = 0.0

        if mit_websuche:
            suchen_limit = int(
                max_suchen if max_suchen is not None else self.lauf["max_suchen_je_aufruf"]
            )
            abrufe_limit = int(
                max_abrufe if max_abrufe is not None else self.lauf["max_abrufe_je_aufruf"]
            )
            max_tool_tokens = int(self.lauf["max_token_je_seite"])
            input_tokens += (suchen_limit + abrufe_limit) * max_tool_tokens
            websuche_usd = suchen_limit * float(self.modelle.get("websuche_usd_je_suche", 0.01))

        return Kosten(
            eingabe_usd=input_tokens / PER_MILLION * preis_ein,
            ausgabe_usd=max_tokens / PER_MILLION * preis_aus,
            cache_lesen_usd=0.0,
            cache_schreiben_usd=0.0,
            websuche_usd=websuche_usd,
        )

    def _schreibe_kosten_fort(self, kosten: Kosten, suchen: int) -> None:
        self.conn.execute(
            "UPDATE runs SET kosten_usd = kosten_usd + ?, suchen = suchen + ? WHERE id = ?",
            (kosten.gesamt_usd, suchen, self.run_id),
        )
        self.conn.commit()

    # ------------------------------------------------------------------ call

    def _rolle(self, name: str) -> dict[str, Any]:
        rollen = self.modelle.get("rollen", {})
        if name not in rollen:
            raise KonfigurationsFehler(f"Unbekannte Rolle '{name}'. Bekannt: {sorted(rollen)}")
        return rollen[name]

    def _werkzeuge(
        self,
        domains: list[str] | None,
        *,
        max_suchen: int | None = None,
        max_abrufe: int | None = None,
        rolle_cfg: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Search and fetch belong together: search finds the page, fetch reads it.

        A search result carries only url, title, page_age and content we cannot
        decrypt, so without fetch there is no roh_text and the quote check has
        nothing to search in.
        """
        # A role may name its own tool versions: the current ones run only on
        # the larger models, and a Haiku role sent them gets HTTP 400.
        w = {**self.modelle["werkzeuge"], **((rolle_cfg or {}).get("werkzeuge") or {})}
        standort = self.lauf["suchstandort"]
        suche: dict[str, Any] = {
            "type": w["websuche"],
            "name": "web_search",
            "max_uses": int(
                max_suchen if max_suchen is not None else self.lauf["max_suchen_je_aufruf"]
            ),
            "user_location": {
                "type": "approximate",
                "country": standort["land"],
                "region": standort["region"],
                "timezone": standort["zeitzone"],
            },
        }
        abruf: dict[str, Any] = {
            "type": w["abruf"],
            "name": "web_fetch",
            "max_uses": int(
                max_abrufe if max_abrufe is not None else self.lauf["max_abrufe_je_aufruf"]
            ),
            "max_content_tokens": int(self.lauf["max_token_je_seite"]),
            "citations": {"enabled": True},
        }
        if domains:
            # allowed_domains and blocked_domains together are a 400 error.
            suche["allowed_domains"] = domains
            abruf["allowed_domains"] = domains
        return [suche, abruf]

    def call(
        self,
        rolle: str,
        prompt: str,
        *,
        system: str | None = None,
        schema: dict[str, Any] | None = None,
        domains: list[str] | None = None,
        mit_websuche: bool = False,
        max_tokens: int | None = None,
        max_suchen: int | None = None,
        max_abrufe: int | None = None,
        effort: str | None = None,
    ) -> Any:
        """One guarded call. Raises BudgetUeberschritten before spending.

        `effort` overrides the role's configured thinking depth for this one
        call. It exists for measurement: thinking tokens are billed as output
        (15 USD per million on Sonnet against 3 for input) and make up roughly
        three quarters of a run's cost, so whether a lower depth reaches the
        same verdict is the single most valuable thing to measure about this
        system -- and ADR-0005 requires it be measured rather than assumed.
        Production stages leave it unset and use config/modelle.yaml.
        """
        rolle_cfg = self._rolle(rolle)
        if max_tokens is None and "max_tokens" not in rolle_cfg:
            raise KonfigurationsFehler(
                f"Rolle '{rolle}' braucht ein positives max_tokens in config/modelle.yaml."
            )
        ausgabe_limit = int(max_tokens if max_tokens is not None else rolle_cfg["max_tokens"])
        if ausgabe_limit <= 0:
            raise KonfigurationsFehler(
                f"Rolle '{rolle}' hat ein ungueltiges max_tokens: {ausgabe_limit}."
            )

        anfrage: dict[str, Any] = {
            "model": rolle_cfg["modell"],
            "max_tokens": ausgabe_limit,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            # Prompt caching for the system prompt (added 14.08.2026).
            #
            # The system prompt is byte-identical across every call of a stage,
            # while the article text differs each time. Anthropic renders
            # `system` BEFORE `messages`, so the stable part is exactly the
            # prefix a cache entry covers -- the volatile part sits after it and
            # cannot invalidate it. Caching is a prefix match, so this ordering
            # is what makes it work at all; it is not an optimisation detail.
            #
            # Measured on run 90: the classify system prompt is 5.308 tokens and
            # was re-sent in full for each of 299 calls -- 1,59 million tokens,
            # 4,76 USD, for text that never changed. A cache read costs ~0,1x
            # and a write ~1,25x of the input price, so the same 388-call run
            # costs about 0,64 USD instead of 6,18. Break-even is two calls.
            #
            # This changes only HOW the prompt is sent, never the prompt text --
            # deliberately, because the prompt checksum is the idempotency key
            # for `assessments`. Editing the text here would invalidate the 299
            # judgements already paid for.
            #
            # Entries live 5 minutes and refresh on each read, so a run stays
            # warm. A prompt below the model's minimum (1024 tokens on Sonnet,
            # 4096 on Haiku) simply is not cached -- silently, and at no extra
            # cost, so the marker is safe to set unconditionally.
            anfrage["system"] = [
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
            ]

        output_config: dict[str, Any] = {}
        # An explicit override wins over the role's configured depth. Haiku
        # rejects the parameter outright (HTTP 400), so a role without `effort`
        # in its config stays without it unless a caller asks for one.
        gewaehlte_tiefe = effort if effort is not None else rolle_cfg.get("effort")
        if gewaehlte_tiefe:
            output_config["effort"] = gewaehlte_tiefe
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        if output_config:
            anfrage["output_config"] = output_config

        if mit_websuche:
            anfrage["tools"] = self._werkzeuge(
                domains, max_suchen=max_suchen, max_abrufe=max_abrufe, rolle_cfg=rolle_cfg
            )

        # A server tool may yield ``pause_turn``. Anthropic requires sending
        # the assistant content back to continue. Every continuation gets a
        # fresh preflight reserve and is capped by config to prevent a loop.
        max_fortsetzungen = int(self.lauf["max_pause_turn_fortsetzungen"])
        fortsetzungen = 0
        alle_inhalte: list[Any] = []
        aktuelle_anfrage = anfrage
        while True:
            # Order matters on the first iteration: credentials are touched
            # only after the whole next call still fits.
            reserve = self.schaetze_kostenreserve(
                rolle_cfg,
                aktuelle_anfrage,
                mit_websuche=mit_websuche,
                max_tokens=ausgabe_limit,
                max_suchen=max_suchen,
                max_abrufe=max_abrufe,
            )
            self.pruefe_budget(reserve.gesamt_usd)
            try:
                antwort = self._hole_client().messages.create(**aktuelle_anfrage)
            except Exception as fehler:
                typisiert = _typisiere_anthropic_fehler(fehler, domains)
                if typisiert is None:
                    raise
                raise typisiert from fehler

            usage = getattr(antwort, "usage", None)
            kosten = kosten_aus_usage(usage, rolle_cfg, self.modelle)
            self._schreibe_kosten_fort(kosten, _suchanfragen(usage))
            inhalt = list(getattr(antwort, "content", []) or [])
            alle_inhalte.extend(inhalt)

            if getattr(antwort, "stop_reason", None) != "pause_turn":
                if fortsetzungen == 0:
                    return antwort
                return SimpleNamespace(
                    content=alle_inhalte,
                    stop_reason=getattr(antwort, "stop_reason", None),
                    usage=usage,
                )

            if fortsetzungen >= max_fortsetzungen:
                grund = (
                    "Server-Tool blieb nach "
                    f"{max_fortsetzungen} konfigurierten Fortsetzungen pausiert."
                )
                self.conn.execute(
                    "UPDATE runs SET abbruchgrund = ? WHERE id = ?", (grund, self.run_id)
                )
                self.conn.commit()
                raise ServerToolFortsetzungUeberschritten(grund)

            fortsetzungen += 1
            aktuelle_anfrage = {
                **anfrage,
                "messages": [
                    anfrage["messages"][0],
                    {"role": "assistant", "content": inhalt},
                ],
            }

    def _hole_client(self) -> Any:
        if self._client is None:
            import anthropic  # imported here so the module loads without the SDK

            max_retries = int(self.lauf.get("anbieter_max_retries", 2))
            if max_retries < 0:
                raise KonfigurationsFehler("anbieter_max_retries darf nicht negativ sein.")
            timeout = float(self.lauf.get("anbieter_timeout_sekunden", 300))
            if timeout <= 0:
                raise KonfigurationsFehler("anbieter_timeout_sekunden muss positiv sein.")
            self._client = anthropic.Anthropic(
                api_key=api_schluessel(self.lauf["keychain"]),
                max_retries=max_retries,
                timeout=timeout,
            )
        return self._client


def json_aus_antwort(antwort: Any) -> dict[str, Any]:
    """Extract the forced-format JSON body from a response.

    With output_config.format set, the first text block is guaranteed to hold
    valid JSON — but we still fail loudly rather than guess if it does not.
    """
    for block in getattr(antwort, "content", []):
        if getattr(block, "type", None) == "text":
            return json.loads(block.text)
    raise ValueError("Die Antwort enthaelt keinen Textblock mit JSON.")


_JSON_OBJEKT_RE = re.compile(r"\{[^{}]*\}")


def json_aus_freitext(antwort: Any) -> dict[str, Any]:
    """The last flat JSON object anywhere in the response's text.

    For calls WITH web search, where the format cannot be forced: the model
    narrates its search in several text blocks ("Ich suche ...") and puts the
    answer last, sometimes inside a code fence. The answer is short and flat
    by design (one domain, one item id), so a flat-object match is enough --
    and whatever is found is checked against the source afterwards anyway.
    """
    texte = [
        str(block.text)
        for block in getattr(antwort, "content", [])
        if getattr(block, "type", None) == "text"
    ]
    for kandidat in reversed(_JSON_OBJEKT_RE.findall("\n".join(texte))):
        try:
            daten = json.loads(kandidat)
        except ValueError:
            continue
        if isinstance(daten, dict):
            return daten
    raise ValueError("Die Antwort enthaelt kein JSON-Objekt.")
