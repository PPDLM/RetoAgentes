from dataclasses import dataclass


@dataclass(frozen=True)
class ActaElectoral:
    urnas: tuple[str, ...]
    por_candidato: tuple[tuple[str, int], ...]
    nulos: int
    robados: int
    motivo: str
    minuto: float

    def tally(self, cerrado: bool) -> dict:
        validos = sum(votos for _, votos in self.por_candidato)
        return {
            "closed": cerrado,
            "deposited": validos + self.nulos,
            "valid": validos,
            "null_votes": self.nulos,
            "by_candidate": dict(self.por_candidato),
        }
