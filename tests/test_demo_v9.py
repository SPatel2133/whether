"""The playable demo: its data come from v9's evidence, its figures match, and no result is loaded before Reveal."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "docs" / "demo"
PAGE = (DEMO / "index.html").read_text(encoding="utf-8")
SUMMARY = json.loads((ROOT / "evidence/v9-google/summary.json").read_text(encoding="utf-8"))
DAYS = json.loads((DEMO / "data/days.json").read_text(encoding="utf-8"))
RESULTS = json.loads((DEMO / "data/results.json").read_text(encoding="utf-8"))
CITIES = json.loads((DEMO / "data/map.json").read_text(encoding="utf-8"))["cities"]


def test_generator_reproduces_the_data(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "scripts/build_demo_v9.py"), "--out", str(tmp_path)], cwd=ROOT, check=True, capture_output=True)
    for name in ("days.json", "results.json"):
        assert (tmp_path / name).read_bytes() == (DEMO / "data" / name).read_bytes()


def test_days_hold_odds_and_no_result():
    assert len(DAYS) == SUMMARY["by_cutoff"]["8"]["predictions"] == len(RESULTS) and set(CITIES) == {day["city"] for day in DAYS} == set(SUMMARY["by_city"])
    for day in DAYS:
        assert set(day) == {"city", "day", "low", "market", "weather", "whether"} and f"{day['city']}-{day['day']}" in RESULTS
        assert all(len(day[key]) == 6 and abs(sum(day[key]) - 1) < 0.005 for key in ("market", "weather", "whether"))


def test_results_load_only_inside_reveal():
    start, end = PAGE.index("async function reveal()"), PAGE.index("function show(won)")
    assert PAGE.count("results.json") == 1 and start < PAGE.index("results.json") < end
    assert '$("reveal").addEventListener("click"' in PAGE and PAGE.count("await reveal()") == 1


def test_page_figures_match_the_evidence():
    overall = SUMMARY["overall"]
    loss, gap = overall["log_loss"], overall["combined_google_minus_market"]
    better = sum(day["whether"][RESULTS[f"{day['city']}-{day['day']}"]] > day["market"][RESULTS[f"{day['city']}-{day['day']}"]] for day in DAYS)
    assert f"{overall['predictions']:,} past predictions" in PAGE and f"On {better} of {len(DAYS):,} mornings" in PAGE and f">{better / len(DAYS):.0%}<" in PAGE
    assert f"was {loss['final_google']:.3f} against the market’s {loss['market']:.3f}" in PAGE and f"{1 - loss['final_google'] / loss['market']:.1%} less error" in PAGE
    assert f"The gap is {-gap['mean']:.3f}, with a 95% range of {-gap['ci95'][1]:.3f} to {-gap['ci95'][0]:.3f}" in PAGE
    rows = [json.loads(line) for line in (ROOT / "evidence/v9-google/evaluation_rows.jsonl").read_text(encoding="utf-8").splitlines()]
    assert f"scores {sum(row['model_google'] for row in rows) / len(rows):.3f} against the market’s {loss['market']:.3f}" in PAGE    # the summary's four digits end in a 5
    trades = overall["trades_google"]
    assert f"{trades['trades']:,} of them made {trades['cents_per_trade']:.1f}¢ each" in PAGE
    assert f"error by {1 - loss['model_google'] / loss['model_now']:.1%}" in PAGE


def test_every_city_bar_starts_at_zero_and_matches():
    bars = re.findall(r'<li>([^<]+)<span><i style="width:([\d.]+)%"></i></span><em>([\d.]+)</em></li>', PAGE)
    gain = {CITIES[code]["name"]: part["log_loss"]["market"] - part["log_loss"]["final_google"] for code, part in SUMMARY["by_city"].items()}
    assert len(bars) == 13 and all(value > 0 for value in gain.values())
    for name, width, shown in bars:
        assert abs(float(width) - 100 * gain[name] / max(gain.values())) < 0.1 and f"{gain[name]:.3f}" == shown


def test_the_limits_stay_on_the_page_and_links_exist():
    for text in ("Nobody could have traded it then", "The market is sharper now", "The trades are pretend", "The weather model alone still loses", "not affiliated with Kalshi"):
        assert text in PAGE
    for path in re.findall(r"github\.com/SPatel2133/whether/blob/main/([^\"#]+)", PAGE):
        assert (ROOT / path).is_file(), path
    assert 'href="v3.html"' in PAGE and (DEMO / "v3.html").is_file() and (DEMO / "fonts/HostGrotesk.woff2").is_file() and (DEMO / "fonts/OFL.txt").is_file()


def test_nothing_is_fetched_from_other_sites():
    assert not re.findall(r'(?:src|href)="https?://(?!github\.com/SPatel2133/)[^"]+"|url\("?https?:|fetch\("https?:', PAGE)
