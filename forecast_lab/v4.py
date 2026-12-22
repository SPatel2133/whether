"""Experiment v4: the registered values of the live 14:00 test and the clock they imply (docs/v4-preregistration.md)."""
from datetime import date, timedelta

from .replay import cutoff_utc
from .util import fingerprint

# sha256 of the canonical JSON of the [registered] tables in configs/v4-live-1400.toml, as printed in the
# pre-registration. Changing a registered value without changing this constant makes every v4 command refuse.
REGISTERED_SHA256 = "b0e8f27e6ade6b35e6a35a131dca387c3178109672078441be00db7cb8b52aae"


class Refusal(Exception):
    """A registered rule forbids what was asked. Nothing was read, computed or written."""


def registered_sha256(cfg):
    return fingerprint(cfg["registered"])


def require_registered(cfg, expected=REGISTERED_SHA256):
    if registered_sha256(cfg) != expected:
        raise Refusal("the [registered] values in the config are not the ones that were pre-registered")


def city(cfg, code):
    """One city's registered series and timezone, with its station names."""
    return {"code": code, **cfg["registered"]["cities"][code], **cfg["stations"][code]}


def window(cfg):
    return tuple(date.fromisoformat(cfg["registered"][key]) for key in ("window_start", "window_end"))


def window_days(cfg):
    start, end = window(cfg)
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def cutoff(cfg, place, day):
    return cutoff_utc(day, cfg["registered"]["cutoff_local"], place["timezone"])


def capture_window(cfg, place, day):
    """The only span in which this city and day may be captured."""
    cut = cutoff(cfg, place, day)
    return tuple(cut + timedelta(minutes=cfg["registered"][key]) for key in ("capture_open_min", "capture_close_min"))
