#!/usr/bin/env python3
"""로또 번호 추천기: 출현 빈도 + 출현 주기 + 동반 출현 확률 기반 5게임 생성 후 푸시 알림 전송.

주의: 로또는 매 회차 독립 추첨이라 어떤 조합도 당첨 확률은 동일합니다(1/8,145,060).
이 프로그램은 '통계적으로 그럴듯한' 번호를 재미로 뽑아 주는 용도입니다.
"""
import json, os, random, sys, time, urllib.parse, urllib.request
from collections import Counter
from itertools import combinations

CACHE = "lotto_history.json"
SOURCES = [
    # 커뮤니티 미러 (전체 회차 한 번에, 해외 IP에서도 접근 가능)
    "https://smok95.github.io/lotto/results/all.json",
]
DH_URL = "https://www.dhlottery.co.kr/common.do?method=getLottoNumber&drwNo={}"
GAMES = 5


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8")


def load_cache():
    if os.path.exists(CACHE):
        with open(CACHE, encoding="utf-8") as f:
            return {int(k): v for k, v in json.load(f).items()}
    return {}


def save_cache(h):
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(h, f)


def fetch_history():
    """회차 -> 당첨번호 6개(보너스 제외). 캐시 + 미러 + 공식 API 순으로 시도."""
    hist = load_cache()
    for src in SOURCES:
        try:
            for d in json.loads(http_get(src)):
                nums = d.get("numbers") or [d.get(f"drwtNo{i}") for i in range(1, 7)]
                n = d.get("draw_no") or d.get("drwNo")
                if n and nums and len(nums) >= 6:
                    hist[int(n)] = sorted(int(x) for x in nums[:6])
            break
        except Exception as e:
            print(f"[warn] {src} 실패: {e}", file=sys.stderr)
    # 공식 API로 최신 회차 보충 (실패해도 무시)
    n = max(hist, default=0) + 1
    while True:
        try:
            d = json.loads(http_get(DH_URL.format(n)))
            if d.get("returnValue") != "success":
                break
            hist[n] = sorted(d[f"drwtNo{i}"] for i in range(1, 7))
            n += 1
        except Exception:
            break
    if not hist:
        sys.exit("당첨 데이터를 가져오지 못했습니다.")
    save_cache(hist)
    return dict(sorted(hist.items()))


def analyze(hist):
    draws = list(hist.values())
    total = len(draws)
    freq = Counter(n for d in draws for n in d)

    # 출현 주기: 번호별 평균 간격 vs 현재 미출현 기간
    due = {}
    for n in range(1, 46):
        idx = [i for i, d in enumerate(draws) if n in d]
        avg_gap = total / len(idx) if idx else total
        cur_gap = total - 1 - idx[-1] if idx else total
        due[n] = cur_gap / avg_gap  # 1 근처면 '나올 때가 됨'

    pair = Counter()
    for d in draws:
        for a, b in combinations(d, 2):
            pair[(a, b)] += 1
    return draws, total, freq, due, pair


def make_games(hist, n_games=GAMES, rng=None):
    rng = rng or random.Random()
    draws, total, freq, due, pair = analyze(hist)
    exp_freq = total * 6 / 45
    exp_pair = total * 15 / 990  # 45C2=990, 한 회차에 쌍 15개

    # 개별 점수: 빈도(높을수록) + 주기(1 근처일수록)
    base = {}
    for n in range(1, 46):
        f = freq[n] / exp_freq
        cyc = 1 - min(abs(due[n] - 1), 1.5) / 1.5  # 0~1
        base[n] = 0.6 * f + 0.4 * (0.5 + cyc)

    def lift(a, b):
        return pair[(min(a, b), max(a, b))] / exp_pair

    games, seen = [], set()
    tries = 0
    while len(games) < n_games and tries < 500:
        tries += 1
        # 시작 번호: 점수 상위권에서 가중 랜덤 (게임마다 다양하게)
        pool = sorted(base, key=base.get, reverse=True)[:15]
        pick = [rng.choices(pool, weights=[base[n] ** 3 for n in pool])[0]]
        while len(pick) < 6:
            cand = [n for n in range(1, 46) if n not in pick]
            # 개별 점수 + 이미 고른 번호들과의 동반 출현 배수
            sc = {n: base[n] * (sum(lift(n, p) for p in pick) / len(pick)) for n in cand}
            top = sorted(cand, key=sc.get, reverse=True)[:6]
            pick.append(rng.choices(top, weights=[sc[n] ** 2 for n in top])[0])
        g = tuple(sorted(pick))
        if g not in seen:
            seen.add(g)
            games.append(g)
    return games, total


def send_notification(text):
    """ntfy(아이폰 푸시) 우선, 텔레그램은 설정돼 있을 때만 추가로 전송."""
    sent = False
    topic = os.getenv("NTFY_TOPIC")
    if topic:
        req = urllib.request.Request(
            f"https://ntfy.sh/{topic}", data=text.encode("utf-8"),
            headers={"Title": "Lotto numbers", "Tags": "game_die"})
        urllib.request.urlopen(req, timeout=20)
        sent = True
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20)
        sent = True
    if not sent:
        print("[info] 알림 설정이 없어 화면에만 출력합니다.")


PICKS = "picks.json"        # 금요일에 뽑은 이번 주 추천 번호
LOG = "results_log.json"    # 주별 결과 기록
PRICE = 1000                # 1게임 가격
FIXED = {4: 50000, 5: 5000}  # 4·5등은 고정 당첨금
RANK_NAME = {1: "1등", 2: "2등", 3: "3등", 4: "4등", 5: "5등"}


def read_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def fetch_draw(n):
    """n회차 당첨번호+보너스. 아직 없으면 None."""
    try:
        d = json.loads(http_get(DH_URL.format(n)))
        if d.get("returnValue") == "success":
            return {"numbers": sorted(d[f"drwtNo{i}"] for i in range(1, 7)),
                    "bonus": d.get("bnusNo")}
    except Exception:
        pass
    try:
        for d in json.loads(http_get(SOURCES[0])):
            if int(d.get("draw_no") or d.get("drwNo") or 0) == n:
                nums = d.get("numbers") or [d.get(f"drwtNo{i}") for i in range(1, 7)]
                return {"numbers": sorted(int(x) for x in nums[:6]),
                        "bonus": d.get("bonus_no") or d.get("bnusNo")}
    except Exception:
        pass
    return None


def rank_of(game, win, bonus):
    m = len(set(game) & set(win))
    if m == 6:
        return m, 1
    if m == 5:
        if bonus is None:
            return m, "2/3"
        return m, 2 if bonus in game else 3
    return m, {4: 4, 3: 5}.get(m, 0)


def do_pick():
    hist = fetch_history()
    target = max(hist) + 1
    picks = read_json(PICKS, {})
    if picks.get("round") == target:      # 같은 회차는 다시 뽑지 않고 그대로 재전송
        games = [tuple(g) for g in picks["games"]]
    else:
        games = make_games(hist)[0]
        write_json(PICKS, {"round": target, "games": games})
    lines = [f"🎱 이번 주 로또 추천 (제{target}회 / {len(hist)}회차 분석)", ""]
    for i, g in enumerate(games):
        lines.append("ABCDE"[i] + "  " + "  ".join(f"{n:02d}" for n in g))
    lines += ["", "토요일 저녁에 결과를 알려 드릴게요.",
              "※ 모든 조합의 당첨 확률은 동일합니다. 재미로만 참고하세요."]
    msg = "\n".join(lines)
    print(msg)
    send_notification(msg)


def do_check():
    picks = read_json(PICKS, {})
    if not picks:
        send_notification("저장된 추천 번호가 없어 결과를 확인할 수 없습니다.")
        return
    n = picks["round"]
    log = read_json(LOG, [])
    if any(r["round"] == n for r in log):
        print("이미 결과를 보낸 회차입니다.")
        return
    draw = None
    for attempt in range(7):               # 추첨 직후엔 데이터가 늦을 수 있어 최대 약 1시간 재시도
        draw = fetch_draw(n)
        if draw:
            break
        print(f"[info] {n}회 결과 아직 없음, 재시도 {attempt + 1}/7")
        time.sleep(600)
    if not draw:
        send_notification(f"제{n}회 당첨번호를 아직 가져오지 못했어요. 동행복권에서 직접 확인해 주세요.")
        return

    win, bonus = draw["numbers"], draw["bonus"]
    head = "  ".join(f"{x:02d}" for x in win) + (f" + {bonus:02d}" if bonus else "")
    lines = [f"🎯 제{n}회 결과", f"당첨번호  {head}", ""]
    won, ranks = 0, []
    for i, g in enumerate(picks["games"]):
        m, r = rank_of(g, win, bonus)
        nums = "  ".join(f"[{x:02d}]" if x in win else f" {x:02d} " for x in g)
        if r == 0:
            res = f"{m}개 일치 · 낙첨"
        elif r == "2/3":
            res = "5개 일치 · 2등 또는 3등 🎉 (보너스 확인 필요)"
        else:
            amt = f" ({FIXED[r]:,}원)" if r in FIXED else " (당첨금은 동행복권에서 확인)"
            res = f"{m}개 일치 · {RANK_NAME[r]} 🎉{amt}"
            won += FIXED.get(r, 0)
        ranks.append(r)
        lines.append(f"{'ABCDE'[i]} {nums} → {res}")
    spent = PRICE * len(picks["games"])
    log.append({"round": n, "spent": spent, "won": won, "ranks": ranks})
    write_json(LOG, log)
    tot_spent = sum(r["spent"] for r in log)
    tot_won = sum(r["won"] for r in log)
    lines += ["", f"이번 주: 구매 {spent:,}원 / 확정 당첨금 {won:,}원",
              f"누적 {len(log)}주: 구매 {tot_spent:,}원 / 확정 당첨금 {tot_won:,}원",
              "(확정 당첨금은 4·5등만 집계, 1~3등은 별도 확인)"]
    msg = "\n".join(lines)
    print(msg)
    send_notification(msg)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "pick"
    do_check() if mode == "check" else do_pick()


if __name__ == "__main__":
    main()
