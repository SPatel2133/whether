"""Experiment v4: the registered values of the live 14:00 test (docs/v4-preregistration.md)."""
from .util import fingerprint

# sha256 of the canonical JSON of the [registered] tables in configs/v4-live-1400.toml, as printed in the
# pre-registration. Changing a registered value without changing this constant makes sealing and scoring refuse.
REGISTERED_SHA256 = "b0e8f27e6ade6b35e6a35a131dca387c3178109672078441be00db7cb8b52aae"


def registered_sha256(cfg):
    return fingerprint(cfg["registered"])
