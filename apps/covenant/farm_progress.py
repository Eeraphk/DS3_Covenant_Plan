"""Local inventory and empirical statistics for the shared farming entry."""

from collections import Counter
from copy import deepcopy
from threading import RLock

from capture import MATERIALS, atomic_json, read_user_json
from concord_route import RouteStop
from material_routes import ROUTE_MATERIALS


ACHIEVEMENT_GOALS = {key: MATERIALS[material] for key, (_, material, _) in ROUTE_MATERIALS.items()}
MAX_COUNT = 999_999


class FarmProgress:
    def __init__(self, path):
        self.path = path
        self.lock = RLock()
        self.error = None
        self.data = {"materials": {}, "receipts": {}, "pending": None}
        try:
            self.data = self._read()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
            self.error = f"无法读取数量账本，请保留原文件并检查。{exc}"

    def _read(self):
        value = read_user_json(self.path)
        if (value["version"] != 1 or not isinstance(value["materials"], dict)
                or not isinstance(value["receipts"], dict)):
            raise ValueError("账本格式有误")
        for key, row in value["materials"].items():
            if key not in ROUTE_MATERIALS or any(type(row[field]) is not int or row[field] < 0
                                                 for field in ("bag", "offered", "kills", "drops")):
                raise ValueError("材料数量有误")
            if row["drops"] > row["kills"]:
                raise ValueError("击杀统计有误")
            # v1 wrote a derived "goal" field. Only an explicit new target
            # overrides the achievement preset when reopening the ledger.
            if (type(row.get("box", 0)) is not int or row.get("box", 0) < 0
                    or type(row.get("confirmed", True)) is not bool
                    or type(row.get("target", 0)) is not int or not 0 <= row.get("target", 0) <= MAX_COUNT):
                raise ValueError("仓库或目标数量有误")
            row.setdefault("box", 0)
            row["goal"] = row.get("target", ACHIEVEMENT_GOALS[key])
        pending = value["pending"]
        if pending is not None and (not isinstance(pending["id"], str)
                                    or pending["material"] not in value["materials"]):
            raise ValueError("待核对记录有误")
        for row in value["receipts"].values():
            if not isinstance(row, dict) or row["material"] not in value["materials"]:
                raise ValueError("收据对应的材料有误")
            # Old and manually reconciled receipts can omit these counters.
            if any(name in row and (type(row[name]) is not int or row[name] < 0)
                   for name in ("units", "kills", "drops")):
                raise ValueError("收据的数量有误")
        return value

    @staticmethod
    def remaining(row):
        if not row.get("confirmed", True):
            return None
        return max(0, row["goal"] - row["bag"] - row.get("box", 0) - row["offered"])

    def _unsettled_round(self):
        pending = self.data["pending"]
        if pending:
            # Older versions could leave a pending marker after saving the round's receipt.
            receipt = self.data["receipts"].get(pending["id"])
            if receipt is None or receipt["material"] != pending["material"]:
                return pending
        return None

    def snapshot(self):
        with self.lock:
            # Old receipts could confirm a pickup without counting any successful kill.
            legacy_drops = Counter(receipt["material"] for receipt in self.data["receipts"].values()
                                   if receipt.get("units", 0) > 0 and receipt.get("drops") == 0
                                   and receipt.get("evidence"))
            rows = []
            for key, (name, _, _) in ROUTE_MATERIALS.items():
                row = self.data["materials"].get(key)
                values = dict(row) if row else {"bag": None, "box": 0, "offered": None, "goal": ACHIEVEMENT_GOALS[key],
                                                "kills": 0, "drops": 0}
                values["preset"] = ACHIEVEMENT_GOALS[key]
                if not values.get("confirmed", True):
                    values.update(bag=None, box=0, offered=None)
                values["kills"] += legacy_drops[key]
                values["drops"] += legacy_drops[key]
                rows.append({"id": key, "name": name, **values,
                             "remaining": self.remaining(row) if row else None})
            return rows, deepcopy(self._unsettled_round())

    def _save(self, data):
        if self.error:
            raise RouteStop(self.error)
        self.path.parent.mkdir(exist_ok=True)
        data["version"] = 1
        atomic_json(self.path, data)
        self.data = data

    def edit(self, rows, reconcile=False):
        with self.lock:
            data = deepcopy(self.data)
            if not isinstance(rows, dict) or set(rows) != set(ROUTE_MATERIALS):
                raise RouteStop("请填写六种供品的库存、已献和目标。")
            for key, row in rows.items():
                prior = data["materials"].get(key, {"kills": 0, "drops": 0})
                if not isinstance(row, dict):
                    raise RouteStop("数量格式有误。")
                fields = {"bag": row.get("bag"), "offered": row.get("offered"),
                          "box": row.get("box", prior.get("box", 0)),
                          "target": row.get("target", prior.get("target", ACHIEVEMENT_GOALS[key]))}
                if any(type(n) is not int or not 0 <= n <= MAX_COUNT for n in fields.values()):
                    raise RouteStop(f"请填写 0 至 {MAX_COUNT} 的整数。")
                data["materials"][key] = {**prior, **fields, "goal": fields["target"], "confirmed": True}
            pending = self._unsettled_round() if reconcile else None
            if pending:
                data["receipts"][pending["id"]] = {"material": pending["material"], "reconciled": True}
                data["pending"] = None
            self._save(data)

    def begin(self, key, receipt, *, unlimited=False):
        with self.lock:
            if key not in ROUTE_MATERIALS or (not unlimited and
                    (key not in self.data["materials"] or not self.data["materials"][key].get("confirmed", True))):
                raise RouteStop("请先在「数量与目标」中确认库存。")
            if self._unsettled_round() or receipt in self.data["receipts"]:
                raise RouteStop("已有一轮待核对，请先确认背包数量。")
            data = deepcopy(self.data)
            if key not in data["materials"]:
                # Keep observed kills/drops and receipts without inventing starting quantities.
                data["materials"][key] = {"confirmed": False, "bag": 0, "box": 0, "offered": 0,
                                          "goal": ACHIEVEMENT_GOALS[key], "kills": 0, "drops": 0}
            data["pending"] = {"id": receipt, "material": key}
            self._save(data)

    def commit(self, receipt, *, units, kills, drops, evidence=(), recovery_note=None):
        with self.lock:
            active = self.data["pending"]
            if receipt in self.data["receipts"]:
                return self.remaining(self.data["materials"][self.data["receipts"][receipt]["material"]])
            if (not active or active["id"] != receipt
                    or any(type(n) is not int for n in (units, kills, drops))
                    or not 0 <= drops <= kills or units < 0):
                raise RouteStop("无法确认本轮计数记录。")
            data = deepcopy(self.data)
            key = active["material"]
            row = data["materials"][key]
            row["bag"] += units
            row["kills"] += kills
            row["drops"] += drops
            data["receipts"][receipt] = {"material": key, "units": units, "kills": kills, "drops": drops,
                                         "evidence": list(evidence)}
            if recovery_note is not None:
                data["receipts"][receipt]["recovery_note"] = recovery_note
            data["pending"] = None
            self._save(data)
            return self.remaining(row)

    def credit_legacy_concord(self, receipt):
        with self.lock:
            if ("concord" not in self.data["materials"] or receipt in self.data["receipts"]
                    or self._unsettled_round() or self.error):
                return
            data = deepcopy(self.data)
            data["materials"]["concord"]["bag"] += 1
            data["receipts"][receipt] = {"material": "concord", "units": 1}
            self._save(data)
