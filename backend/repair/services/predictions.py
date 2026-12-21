"""Previsões dos cards e do dock - funções puras, sem I/O.

SAÍDA ESTIMADA DA LINHA (cards NOK): quando o motor reprovado sai da linha e
chega à mecânica. Depende do modo da origem no catálogo:
  STATIONS  takt da linha x estações até a saída, contado da abertura, na janela útil;
  TIMER     prazo congelado no registro = tempo restante do ciclo + folga;
  FIXED     tempo fixo desde a abertura, na janela útil;
  NONE      sem cronômetro (cadastro manual).

LIBERAÇÃO PARA SEQUÊNCIA (EM REPARO, ou NOK/AGUARDANDO TESTE retido na
mecânica): o motor precisa voltar antes de a sua vaga chegar à posição alvo
da fila de sequenciamento.
  motores até o alvo = posição - alvo
  tempo = ciclo restante (0..takt) + (motores - 1) x takt; no alvo ou antes = prazo atingido.

RETRABALHO: NOK que voltou do teste não tem previsão de linha.

Card e dock usam a mesma função (`build_card`), então contam a mesma história.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from django.utils import timezone

from .. import catalog
from .. import constants as C
from ..models import format_row_version

LINE_REASON_TEXT = {
    "NO_LINE_TIMER": "Origem sem cronômetro até a mecânica",
    "ORIGIN_NOT_MAPPED": "Origem sem previsão de linha",
    "LINE_DATA_UNAVAILABLE": "Takt da linha indisponível",
    "LINE_TIMER_NOT_STARTED": "Cronômetro não iniciado no registro",
    "INVALID_OPENED_AT": "Data de abertura inválida",
    "INVALID_REWORK_COUNT": "Contador de retrabalho inválido",
}
RELEASE_REASON_TEXT = {
    "SERIAL_NOT_FOUND": "Motor fora da fila de sequenciamento",
    "POSITION_INVALID": "Motor repetido ou sem posição na fila",
    "SEQUENCE_UNAVAILABLE": "Fila de sequenciamento indisponível",
    "SNAPSHOT_STALE": "Leitura da fila desatualizada",
}


# --- utilitários ------------------------------------------------------------
def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _number(value: Any, *, allow_zero: bool = False) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number) or number < 0 or (number == 0 and not allow_zero):
        return None
    return number


def local(value: datetime) -> datetime:
    return timezone.localtime(value)


def format_short(value: datetime | None) -> str:
    return local(value).strftime("%d/%m %H:%M") if isinstance(value, datetime) else "-"


def format_full(value: datetime | None) -> str:
    return local(value).strftime("%d/%m/%Y %H:%M") if isinstance(value, datetime) else "-"


def hms(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def countdown_minutes(seconds: float) -> str:
    if seconds <= 0:
        return "Prazo atingido"
    return f"{math.ceil(seconds / 60.0)} min"


def add_seconds_in_work_window(start: datetime | None, seconds: int) -> datetime | None:
    """Soma segundos contando só a janela útil diária do catálogo (ex.: 06:00-23:00).

    Fora da janela o relógio para e continua no início da janela do dia seguinte.
    Não inventa regra de fim de semana (igual ao projeto original).
    """
    if start is None or seconds is None or seconds < 0:
        return None
    cat = catalog.get_catalog()
    current = local(start)
    remaining = int(seconds)

    def window(day: datetime) -> tuple[datetime, datetime]:
        begin = day.replace(hour=cat.work_start.hour, minute=cat.work_start.minute, second=0, microsecond=0)
        end = day.replace(hour=cat.work_end.hour, minute=cat.work_end.minute, second=0, microsecond=0)
        return begin, end

    while remaining > 0:
        begin, end = window(current)
        if current < begin:
            current = begin
        elif current >= end:
            current = window(current + timedelta(days=1))[0]
            continue
        available = int((end - current).total_seconds())
        if remaining <= available:
            return current + timedelta(seconds=remaining)
        remaining -= available
        current = window(current + timedelta(days=1))[0]
    return current


# --- previsões --------------------------------------------------------------
def _forecast(kind: str = "UNAVAILABLE", reason: str = "UNAVAILABLE") -> dict[str, Any]:
    return {
        "type": kind,
        "available": False,
        "state": "UNAVAILABLE",
        "reason": reason,
        "dueAt": None,
        "minutes": None,
    }


def _available(result: dict[str, Any], due_at: datetime, now: datetime) -> dict[str, Any]:
    remaining = (due_at - now).total_seconds()
    result.update(
        available=True,
        dueAt=due_at,
        minutes=math.ceil(max(remaining, 0) / 60.0),
        state="DUE" if remaining <= 0 else "AVAILABLE",
        reason="OK",
    )
    return result


def _queue_entry(snapshot: dict[str, Any], serial: str) -> list[dict[str, Any]]:
    queue = ((snapshot or {}).get("sequence") or {}).get("queue") or []
    key = _text(serial).upper()
    return [item for item in queue if _text(item.get("engineSerial")).upper() == key]


def is_held(snapshot: dict[str, Any], serial: str) -> bool:
    """Motor marcado como retido na mecânica/teste na fila de sequenciamento."""
    hold = _text(catalog.get_catalog().release.get("holdLocal")).upper()
    entries = _queue_entry(snapshot, serial)
    return bool(entries) and _text(entries[0].get("local")).upper() == hold


def start_line_timer(
    origin_code: str, snapshot: dict[str, Any], now: datetime, detected_at: datetime | None = None
) -> tuple[datetime | None, int | None]:
    """Prazo congelado no registro do NOK (origens TIMER). Nunca lança erro.

    O tempo restante do ciclo vem da última leitura da linha, descontado o tempo
    desde a leitura. Desvio antigo (recuperação de atraso) não ganha prazo falso.
    """
    rule = catalog.origin_rule(origin_code)
    if rule is None or rule.mode != "TIMER":
        return None, None
    cat = catalog.get_catalog()
    if detected_at is not None and (now - detected_at).total_seconds() > cat.line_exit.get("timerMaxAgeSeconds", 300):
        return None, None
    line = ((snapshot or {}).get("lines") or {}).get(rule.line or "") or {}
    left = _number(line.get("timeLeftSeconds"), allow_zero=True)
    read_at = (snapshot or {}).get("readAt")
    if left is None or not line.get("running", True) or not isinstance(read_at, datetime):
        return None, None
    elapsed = (now - read_at).total_seconds()
    if elapsed > cat.release.get("snapshotMaxAgeSeconds", 75) or left > rule.max_time_left_seconds:
        return None, None
    left_now = max(left - max(elapsed, 0), 0)
    return now + timedelta(seconds=left_now + rule.extra_seconds), int(left_now)


def line_prediction(case: dict[str, Any], snapshot: dict[str, Any], now: datetime) -> dict[str, Any]:
    result = _forecast("LINE_EXIT", "LINE_DATA_UNAVAILABLE")
    result.update(
        lineMode=None, taktSeconds=None, stations=None, timeLeftSeconds=None, extraSeconds=None, exitSeconds=None
    )
    if _text(case.get("CURRENT_STATUS")).upper() != C.NOK:
        result.update(type="UNAVAILABLE", state="NOT_APPLICABLE", reason="NOT_NOK")
        return result
    rework = case.get("REWORK_COUNT") or 0
    if not isinstance(rework, int) or rework < 0:
        result["reason"] = "INVALID_REWORK_COUNT"
        return result
    if rework > 0:
        result.update(type="REWORK", state="REWORK", reason="RETURN_AFTER_REPAIR_OR_TEST")
        return result
    rule = catalog.origin_rule(catalog.normalize_origin(case.get("ORIGIN")))
    if rule is None:
        result["reason"] = "ORIGIN_NOT_MAPPED"
        return result
    result["lineMode"] = rule.mode
    if rule.mode == "NONE":
        result["reason"] = "NO_LINE_TIMER"
        return result
    if rule.mode == "TIMER":
        due_at = case.get("LINE_EXIT_DUE_AT")
        if not isinstance(due_at, datetime):
            result["reason"] = "LINE_TIMER_NOT_STARTED"
            return result
        result.update(timeLeftSeconds=case.get("LINE_TIME_LEFT_SECONDS"), extraSeconds=rule.extra_seconds)
        return _available(result, due_at, now)
    opened_at = case.get("OPENED_AT")
    if not isinstance(opened_at, datetime):
        result["reason"] = "INVALID_OPENED_AT"
        return result
    if rule.mode == "FIXED":
        result["exitSeconds"] = rule.seconds
        return _available(result, add_seconds_in_work_window(opened_at, rule.seconds), now)
    # STATIONS: ancorado na abertura da visita, nunca no refresh (o prazo não "anda").
    line = ((snapshot or {}).get("lines") or {}).get(rule.line or "") or {}
    takt = _number(line.get("taktSeconds"))
    if takt is None:
        return result
    seconds = int(takt * rule.stations)
    if seconds <= 0:
        return result
    result.update(taktSeconds=takt, stations=rule.stations, exitSeconds=seconds)
    return _available(result, add_seconds_in_work_window(opened_at, seconds), now)


def release_prediction(case: dict[str, Any], snapshot: dict[str, Any], now: datetime) -> dict[str, Any]:
    rel = catalog.get_catalog().release
    result = _forecast("RELEASE", "SEQUENCE_UNAVAILABLE")
    result.update(
        queuePosition=None,
        local=None,
        motorsToTarget=None,
        remainingCycleSeconds=None,
        releaseSeconds=None,
        targetPosition=rel["targetPosition"],
        stopped=False,
    )
    sequence = (snapshot or {}).get("sequence") or {}
    read_at = (snapshot or {}).get("readAt")
    if not sequence.get("available") or not isinstance(read_at, datetime):
        return result
    if (now - read_at).total_seconds() > rel["snapshotMaxAgeSeconds"]:
        result["reason"] = "SNAPSHOT_STALE"
        return result
    entries = _queue_entry(snapshot, _text(case.get("ENGINE_SERIAL")))
    if not entries:
        result["reason"] = "SERIAL_NOT_FOUND"
        return result
    if len(entries) != 1 or entries[0].get("position") is None:
        result["reason"] = "POSITION_INVALID"
        return result
    takt = int(_number(sequence.get("taktSeconds")) or rel["taktSeconds"])
    raw_remaining = _number(sequence.get("remainingSeconds"))
    stopped = raw_remaining is None or not sequence.get("running", True)
    remaining = 0 if raw_remaining is None else max(0, min(int(raw_remaining), takt))
    position = int(entries[0]["position"])
    motors = max(position - rel["targetPosition"], 0)
    seconds = remaining + (motors - 1) * takt if motors > 0 else 0
    result.update(
        queuePosition=position,
        local=_text(entries[0].get("local")),
        motorsToTarget=motors,
        remainingCycleSeconds=remaining,
        releaseSeconds=seconds,
        stopped=stopped,
    )
    return _available(result, read_at + timedelta(seconds=seconds), now)


def get_forecast(case: dict[str, Any], snapshot: dict[str, Any], now: datetime) -> dict[str, Any]:
    """EM REPARO: liberação. NOK/AGUARDANDO TESTE: liberação se retido na fila; NOK: saída da linha."""
    status = _text(case.get("CURRENT_STATUS")).upper()
    serial = _text(case.get("ENGINE_SERIAL"))
    if status == C.IN_REPAIR or (status in (C.NOK, C.REPAIRED) and is_held(snapshot, serial)):
        return release_prediction(case, snapshot, now)
    if status == C.NOK:
        return line_prediction(case, snapshot, now)
    result = _forecast("UNAVAILABLE", "STATUS_NOT_APPLICABLE")
    result["state"] = "NOT_APPLICABLE"
    return result


# --- montagem do card --------------------------------------------------------
def available_actions(status: str, rework_count: int, is_open: bool = True) -> dict[str, bool]:
    """Ações do dock. A regra de verdade continua nos comandos; isto só decide os botões."""
    return {
        "startRepair": is_open and status == C.NOK,
        "completeRepair": is_open and status == C.IN_REPAIR,
        "returnToNok": is_open and status == C.REPAIRED,
        "confirmOk": is_open and status == C.REPAIRED,
        "directOk": is_open and status == C.NOK and (rework_count or 0) >= 1,
        "addOccurrence": is_open and status in (C.NOK, C.IN_REPAIR),
        "addComment": is_open,
    }


def prediction_view(prediction: dict[str, Any], rework_count: int, status: str, now: datetime) -> dict[str, Any]:
    """Textos do painel de previsão (iguais no card e no dock)."""
    view: dict[str, Any] = {
        "visible": False,
        "type": prediction["type"],
        "state": prediction["state"],
        "reason": prediction["reason"],
        "title": "",
        "value": "",
        "at": "",
        "detail": "",
        "dueAt": prediction["dueAt"].isoformat() if isinstance(prediction.get("dueAt"), datetime) else None,
        "countdown": None,
    }
    cat = catalog.get_catalog()
    if prediction["type"] == "RELEASE":
        view.update(visible=True, title=cat.release["title"])
        if not prediction["available"]:
            view["value"] = "Previsão indisponível"
            view["detail"] = RELEASE_REASON_TEXT.get(prediction["reason"], prediction["reason"])
            return view
        left = (prediction["dueAt"] - now).total_seconds()
        view.update(countdown="HMS", value=hms(left) if left > 0 else "Prazo atingido")
        view["at"] = "PREV. " + format_short(prediction["dueAt"]) if left > 0 else ""
        motors = prediction["motorsToTarget"]
        target = prediction["targetPosition"]
        parts = [
            f"Posição {prediction['queuePosition']}",
            f"{motors} motores até a pos. {target}" if motors > 0 else f"Dentro das {target} primeiras",
        ]
        if prediction["local"]:
            parts.append(prediction["local"])
        if prediction["stopped"]:
            parts.append("Sequência parada")
        if rework_count:
            parts.append("Retrabalho")
        view["detail"] = " | ".join(parts)
        return view
    if prediction["type"] == "REWORK":
        view.update(
            visible=True,
            title="RETRABALHO",
            value="Retorno após teste/reparo",
            detail="Aguardando início de novo reparo",
        )
        return view
    if status != C.NOK:
        return view
    view.update(visible=True, title=cat.line_exit["title"], value="Previsão não disponível")
    view["detail"] = LINE_REASON_TEXT.get(prediction["reason"], "")
    if not prediction["available"]:
        return view
    left = (prediction["dueAt"] - now).total_seconds()
    view["at"] = "PREV. " + format_short(prediction["dueAt"])
    if prediction["lineMode"] == "TIMER":
        view.update(countdown="HMS", value=hms(left) if left > 0 else "Prazo atingido")
        time_left = prediction.get("timeLeftSeconds")
        extra = (prediction.get("extraSeconds") or 0) // 60
        view["detail"] = (
            f"Ciclo restante {time_left}s no registro + {extra} min"
            if time_left is not None
            else f"Prazo do registro + {extra} min"
        )
    elif prediction["lineMode"] == "FIXED":
        view.update(countdown="MINUTES", value=countdown_minutes(left))
        view["detail"] = f"Tempo fixo de {prediction['exitSeconds'] // 60} min desde o registro"
    else:
        view.update(countdown="MINUTES", value=countdown_minutes(left))
        takt = f"{prediction['taktSeconds']:.1f}".replace(".", ",")
        view["detail"] = f"Takt {takt}s × {prediction['stations']} estações"
    return view


def card_occurrence_lines(case: dict[str, Any], occurrences: Iterable[Any]) -> tuple[list[dict[str, str]], int]:
    """Linhas de desvio do card: a mais recente por origem (origem da visita primeiro).

    Depois de um retrabalho, NOK/EM REPARO mostram só o que entrou depois da última
    conclusão de reparo (ou a ocorrência mais recente, se não houver nada novo).
    O dock continua mostrando todas.
    """
    items = sorted(occurrences, key=lambda o: (_attr(o, "created_at"), _attr(o, "id")))
    first_id: dict[str, int] = {}
    for item in items:
        first_id.setdefault(_attr(item, "origin"), _attr(item, "id"))
    status = _text(case.get("CURRENT_STATUS")).upper()
    last_completion = case.get("LAST_REPAIR_COMPLETED_AT")
    if (case.get("REWORK_COUNT") or 0) > 0 and status in (C.NOK, C.IN_REPAIR) and isinstance(last_completion, datetime):
        recent = [item for item in items if _attr(item, "created_at") > last_completion]
        items = recent or items[-1:]
    latest: dict[str, Any] = {}
    for item in items:
        latest[_attr(item, "origin")] = item
    case_origin = _text(case.get("ORIGIN"))
    order = sorted(latest, key=lambda origin: (0 if origin == case_origin else 1, first_id.get(origin, 0), origin))
    lines = [
        {
            "origin": origin,
            "originLabel": catalog.origin_label(origin),
            "description": _text(_attr(latest[origin], "description")) or "Sem descrição",
        }
        for origin in order
    ]
    if not lines:
        lines = [
            {
                "origin": case_origin,
                "originLabel": catalog.origin_label(case_origin),
                "description": _text(case.get("OCCURRENCE_SUMMARY")) or "Sem descrição",
            }
        ]
    visible = lines[: C.CARD_MAX_DEVIATION_LINES]
    return visible, len(lines) - len(visible)


def _attr(item: Any, name: str) -> Any:
    return item.get(name) if isinstance(item, dict) else getattr(item, name)


def build_card(
    case: dict[str, Any], snapshot: dict[str, Any], now: datetime, occurrences: Iterable[Any] = ()
) -> dict[str, Any]:
    """Uma linha da fila (ou o caso do dock) + leitura da linha -> dados do card."""
    status = _text(case.get("CURRENT_STATUS")).upper()
    rework = case.get("REWORK_COUNT") or 0
    summary = case.get("REPAIR_SUMMARY") if status == C.REPAIRED else None
    summary = _text(summary) or _text(case.get("OCCURRENCE_SUMMARY")) or "Sem descrição"
    status_at = case.get("STATUS_AT")
    age = int(max((now - status_at).total_seconds(), 0) // 60) if isinstance(status_at, datetime) else 0
    meta = f"NO STATUS {age // 60}h {age % 60:02d}min"
    if status == C.IN_REPAIR:
        meta = f"INÍCIO REPARO {format_short(status_at)} | {meta}"
    else:
        meta = f"ENTRADA {format_short(case.get('OPENED_AT'))} | {meta}"
    lines, more = card_occurrence_lines(case, occurrences)
    prediction = get_forecast(case, snapshot, now)
    origin = _text(case.get("ORIGIN"))
    entry_mode = _text(case.get("ENTRY_MODE"))
    return {
        "caseId": case.get("CASE_ID"),
        "engineSerial": _text(case.get("ENGINE_SERIAL")),
        "visitNumber": case.get("VISIT_NUMBER") or 0,
        "engineType": _text(case.get("ENGINE_TYPE")),
        "origin": origin,
        "originLabel": catalog.origin_label(origin),
        "entryMode": entry_mode,
        "entryModeLabel": C.ENTRY_MODE_DISPLAY.get(entry_mode, entry_mode),
        "currentStatus": status,
        "statusDisplay": C.STATUS_DISPLAY.get(status, status),
        "reworkCount": rework,
        "rowVersion": format_row_version(case.get("ROW_VERSION")),
        "summaryText": summary,
        "metaText": meta,
        "occurrenceLines": lines,
        "moreDeviations": more,
        "prediction": prediction_view(prediction, rework, status, now),
        "actions": available_actions(status, rework, case.get("CLOSED_AT") is None),
    }
