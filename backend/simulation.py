"""Discrete-minute, reproducible synthetic restaurant experiment."""
import random


def run(seed=42, guests=60, horizon=240):
    rng = random.Random(seed)
    # Generated once and shared unchanged by both schedulers.
    parties = []
    for index in range(guests):
        issue = rng.randrange(0, max(1,horizon//2))
        arrival = issue + rng.randrange(0,46)
        parties.append({"id":index,"issue":issue,"arrival":arrival,
                        "size":rng.choice([1,2,2,3,4,4,5,6]),"meal":rng.randrange(25,71)})
    parties.sort(key=lambda p:(p["issue"],p["id"]))
    capacities = [2,2,4,4,6]

    def simulate(dynamic):
        tables = [{"capacity":c,"free_at":0,"busy":0} for c in capacities]
        served = set()
        waits = []
        overtakes = 0
        for minute in range(horizon):
            for table in tables:
                if table["free_at"]>minute:
                    continue
                queue = [p for p in parties if p["issue"]<=minute and p["id"] not in served
                         and p["size"]<=table["capacity"]]
                if not queue:
                    continue
                if dynamic:
                    eligible = [p for p in queue if p["arrival"]<=minute]
                    if not eligible:
                        continue
                    chosen = eligible[0]
                    overtakes += sum(p["arrival"]>minute for p in queue[:queue.index(chosen)])
                else:
                    chosen = queue[0]
                    if chosen["arrival"]>minute:
                        continue
                served.add(chosen["id"])
                waits.append(minute-chosen["arrival"])
                duration = min(chosen["meal"],horizon-minute)
                table["busy"] += duration
                table["free_at"] = minute+chosen["meal"]
        busy = sum(t["busy"] for t in tables)
        return {"served":len(served),"unserved":guests-len(served),
                "average_wait_minutes":round(sum(waits)/len(waits),2) if waits else 0,
                "table_utilization":round(busy/(len(tables)*horizon),4),
                "idle_table_minutes":len(tables)*horizon-busy,
                "overtakes_absent_head":overtakes}

    fifo = simulate(False)
    dynamic = simulate(True)
    return {"synthetic":True,"seed":seed,"guests":guests,"horizon_minutes":horizon,
            "table_capacities":capacities,"scenario":parties,
            "metrics":{"fifo":fifo,"dynamic":dynamic},
            "definitions":{"fifo":"同桌型按取号顺序；队首未到店时空桌等待",
                           "dynamic":"跳过未到店顾客，安排最早取号的已到店顾客",
                           "average_wait_minutes":"已入座顾客从实际到店到入座的平均分钟数",
                           "table_utilization":"实验时段内已占用餐桌分钟 / 全部餐桌可用分钟"}}
