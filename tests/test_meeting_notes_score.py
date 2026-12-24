"""Self-check of the meeting-notes bench (no model): parsing, matching, noise."""
import json
import tomllib

import bench_meeting_notes as bench

SPEC = tomllib.loads((bench.CASES / "attendu.toml").read_text(encoding="utf-8"))

answer = json.dumps({
    "decisions": ["Le séminaire aura lieu à Lyon les 18 et 19 mars.",     # plain string, two in one
                  {"texte": "La machine à café est un risque"}],
    "actions": [{"qui": "Laurence", "quoi": "Demander des devis aux hôtels"},
                {"qui": "inconnu", "quoi": "Envoyer le sondage"},
                {"qui": "moi", "quoi": "Organiser le karaoké"}]})
s = bench.score(SPEC["seminaire"], f"```json\n{answer}\n```")
assert (s["decisions"], s["actions"]) == (2, 2), s
assert len(s["invented"]) == 1 and len(s["traps"]) == 1, s
assert len(s["misattributed"]) == 1 and len(s["unowned"]) == 1, s
assert bench.score(SPEC["seminaire"], "désolé")["illisible"]

clean = bench.transcript("erp", 60, 0.0)
assert clean[2] == 0 and bench.transcript("erp", 60, 0.11) == bench.transcript("erp", 60, 0.11)
assert 0.07 < bench.transcript("erp", 60, 0.11)[2] < 0.15
print("ok")
