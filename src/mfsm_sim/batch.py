"""Array execution of MFSM-SIM-1's ordered, cash-constrained transitions.

Each column of holder state keeps its original execution order. NumPy's
transcendentals can differ from ``math`` by a few ulps; no trading rule or
execution integral is approximated. Scalar worlds are materialized only when
requested, rather than at every particle transition.
"""

from __future__ import annotations

import numpy as np

from mfsm_reference.economy import Account

from .world import Holder, World, WorldLaw


_MODES = ("NORMAL", "MARGIN", "DEFAULT", "MARGIN_FAILURE")
_ACCOUNTS = ("dealer", "buyer", "noise", "dumper", "trader", "informed")


class BatchWorld:
    """Mutable parallel worlds, including heterogeneous laws and padded holders."""

    def __init__(self, worlds: tuple[World, ...], laws: tuple[WorldLaw, ...]):
        if len(worlds) != len(laws) or not worlds:
            raise ValueError("worlds and laws must have the same positive length")
        self.laws = tuple(laws)
        self._data = {}
        for name in ("value", "anchor", "tick"):
            self._data[name] = np.array([getattr(w, name) for w in worlds],
                                        dtype=int if name == "tick" else float)
        for name in _ACCOUNTS:
            for field in ("cash", "units"):
                self._data[f"{name}_{field}"] = np.array(
                    [getattr(getattr(w, name), field) for w in worlds], dtype=float)
        base_fields = ("impact", "inventory_limit", "maintenance", "restore",
                       "buyer_speed", "delay", "deadline", "currency_tolerance",
                       "lot_units")
        law_fields = ("value_volatility", "anchor_speed", "reference_inventory",
                      "noise_scale", "news_size", "dump_units", "informed_share",
                      "informed_speed", "terminal_liquidation", "freeze_when_all_terminal")
        for name in base_fields:
            self._data[name] = np.array([getattr(l.base, name) for l in laws],
                                        dtype=int if name in ("delay", "deadline") else float)
        for name in law_fields:
            self._data[name] = np.array([getattr(l, name) for l in laws],
                                        dtype=bool if name in ("terminal_liquidation",
                                                               "freeze_when_all_terminal") else float)
        self._data["shock_tick"] = np.array(
            [-1 if l.shock_tick is None else l.shock_tick for l in laws])
        self._data["exponential"] = np.array(
            [l.base.impact_curve == "exponential" for l in laws])
        self._data["fixed_lot"] = np.array(
            [l.base.liquidation_rule == "fixed_lot" for l in laws])
        holder_count = np.array([len(w.holders) for w in worlds])
        self._data["holder_count"] = holder_count
        shape = (self.count, int(holder_count.max()))
        for field in ("holder_cash", "holder_units", "debt"):
            self._data[field] = np.zeros(shape)
        self._data["breach_ticks"] = np.zeros(shape, dtype=int)
        self._data["mode"] = np.zeros(shape, dtype=np.int8)
        self._data["present"] = np.arange(shape[1])[None, :] < holder_count[:, None]
        for i, world in enumerate(worlds):
            for j, holder in enumerate(world.holders):
                self._data["holder_cash"][i, j] = holder.account.cash
                self._data["holder_units"][i, j] = holder.account.units
                self._data["debt"][i, j] = holder.debt
                self._data["breach_ticks"][i, j] = holder.breach_ticks
                self._data["mode"][i, j] = _MODES.index(holder.mode)
        history_width = int(self._data["delay"].max())
        self._data["signals"] = np.zeros((self.count, history_width))
        self._data["history_length"] = np.array([len(w.signals) for w in worlds])
        self._data["trader_trade"] = np.zeros(self.count)
        for i, world in enumerate(worlds):
            if len(world.signals) > laws[i].base.delay:
                raise ValueError("signal history exceeds the declared delay")
            if world.signals:
                self._data["signals"][i, -len(world.signals):] = world.signals

    @property
    def count(self):
        return len(self.laws)

    @property
    def trader_cash(self):
        return self._data["trader_cash"]

    @property
    def trader_units(self):
        return self._data["trader_units"]

    def _prices(self, indices):
        d = self._data
        inventory = d["dealer_units"][indices] - d["reference_inventory"][indices]
        exponent = -d["impact"][indices] * inventory
        exponential = d["exponential"][indices]
        result = np.empty_like(inventory)
        result[exponential] = (d["anchor"][indices][exponential]
                               * np.exp(exponent[exponential]))
        result[~exponential] = (d["anchor"][indices][~exponential]
                                / (1 - exponent[~exponential]))
        if np.any(~np.isfinite(result) | (result <= 0)):
            raise ValueError("mark outside floating-point domain")
        return result

    def marks(self):
        return self._prices(slice(None))

    def _trade(self, cash, units, orders):
        """Signed filled quantities; cash and units are mutable state views."""
        d = self._data
        filled = np.zeros(self.count)
        for buying in (True, False):
            idx = np.flatnonzero(orders > 0 if buying else orders < 0)
            if not len(idx):
                continue
            price = self._prices(idx)
            impact = d["impact"][idx]
            exp_curve = d["exponential"][idx] & (impact != 0)
            hyp_curve = ~d["exponential"][idx] & (impact != 0)
            inventory = d["dealer_units"][idx] - d["reference_inventory"][idx]
            scale = 1 + impact * inventory
            available_cash = cash[idx] if buying else d["dealer_cash"][idx]
            limit = available_cash / price
            if buying:
                limit[exp_curve] = np.log1p(
                    impact[exp_curve] * available_cash[exp_curve] / price[exp_curve]
                ) / impact[exp_curve]
                limit[hyp_curve] = scale[hyp_curve] * -np.expm1(
                    -impact[hyp_curve] * available_cash[hyp_curve] / d["anchor"][idx][hyp_curve]
                ) / impact[hyp_curve]
                quantity = np.minimum(np.minimum(orders[idx], d["dealer_units"][idx]), limit)
            else:
                room = np.maximum(0.0, d["inventory_limit"][idx] - d["dealer_units"][idx])
                fraction = impact[exp_curve] * available_cash[exp_curve] / price[exp_curve]
                exp_limit = np.full(len(fraction), np.inf)
                finite = fraction < 1
                exp_limit[finite] = -np.log1p(-fraction[finite]) / impact[exp_curve][finite]
                limit[exp_curve] = exp_limit
                proceeds_room = d["anchor"][idx][hyp_curve] * np.log1p(
                    impact[hyp_curve] * room[hyp_curve] / scale[hyp_curve]
                ) / impact[hyp_curve]
                # Scalar sell_limit evaluates expm1 only if dealer cash cannot
                # buy all remaining room; this also avoids needless overflow.
                hyp_limit = room[hyp_curve].copy()
                constrained = proceeds_room > available_cash[hyp_curve]
                hyp_limit[constrained] = scale[hyp_curve][constrained] * np.expm1(
                    impact[hyp_curve][constrained] * available_cash[hyp_curve][constrained]
                    / d["anchor"][idx][hyp_curve][constrained]
                ) / impact[hyp_curve][constrained]
                limit[hyp_curve] = hyp_limit
                quantity = np.minimum(np.minimum(-orders[idx], units[idx]), np.minimum(room, limit))
            amount = price * quantity
            if buying:
                amount[exp_curve] = price[exp_curve] * np.expm1(
                    impact[exp_curve] * quantity[exp_curve]) / impact[exp_curve]
                amount[hyp_curve] = d["anchor"][idx][hyp_curve] * -np.log1p(
                    -impact[hyp_curve] * quantity[hyp_curve] / scale[hyp_curve]) / impact[hyp_curve]
            else:
                amount[exp_curve] = price[exp_curve] * -np.expm1(
                    -impact[exp_curve] * quantity[exp_curve]) / impact[exp_curve]
                amount[hyp_curve] = d["anchor"][idx][hyp_curve] * np.log1p(
                    impact[hyp_curve] * quantity[hyp_curve] / scale[hyp_curve]) / impact[hyp_curve]
            amount = np.minimum(available_cash, amount)
            direction = 1 if buying else -1
            cash[idx] -= direction * amount
            units[idx] += direction * quantity
            d["dealer_cash"][idx] += direction * amount
            d["dealer_units"][idx] -= direction * quantity
            filled[idx] = direction * quantity
        return filled

    def advance(self, value_shocks, noise_orders, trader_orders=None, *, active=None):
        """Advance active rows, returning mark, volume and signed volume arrays.

        Inactive rows remain unchanged and publish zero volume. Frozen terminal
        worlds obey the scalar tick and start-of-tick default behavior.
        """
        d = self._data
        value_shocks = np.asarray(value_shocks, dtype=float)
        noise_orders = np.asarray(noise_orders, dtype=float)
        trader_orders = (np.zeros(self.count) if trader_orders is None
                         else np.asarray(trader_orders, dtype=float))
        active = (np.ones(self.count, dtype=bool) if active is None
                  else np.asarray(active, dtype=bool).copy())
        if any(a.shape != (self.count,) for a in (value_shocks, noise_orders, trader_orders, active)):
            raise ValueError("draws, orders and active mask must have one entry per world")
        if np.any(active & (d["dealer_units"] > d["inventory_limit"])):
            raise ValueError("dealer inventory exceeds its limit")
        before = self.marks()
        equity = d["holder_cash"] + before[:, None] * d["holder_units"] - d["debt"]
        default = (active[:, None] & d["present"] & (d["mode"] < 2)
                   & (equity < -d["currency_tolerance"][:, None]))
        d["mode"][default] = 2
        terminal = np.all((d["mode"] >= 2) | ~d["present"], axis=1)
        active &= ~(d["freeze_when_all_terminal"] & terminal)
        idx = np.flatnonzero(active)
        volatile = idx[d["value_volatility"][idx] != 0]
        d["value"][volatile] *= np.exp(d["value_volatility"][volatile] * value_shocks[volatile])
        shock_now = active & (d["shock_tick"] >= 0) & (d["tick"] == d["shock_tick"])
        if np.any(shock_now & (d["news_size"] > 0) & (d["news_size"] >= d["value"])):
            raise ValueError("news size would make value nonpositive")
        d["value"][shock_now] -= d["news_size"][shock_now]
        news_active = ((d["informed_share"] > 0) & (d["news_size"] > 0)
                       & (d["shock_tick"] >= 0) & (d["tick"] >= d["shock_tick"]))
        target = d["value"] + np.where(news_active, d["informed_share"] * d["news_size"], 0.0)
        instant = idx[d["anchor_speed"][idx] == 1]
        gradual = idx[d["anchor_speed"][idx] != 1]
        d["anchor"][instant] = target[instant]
        d["anchor"][gradual] += d["anchor_speed"][gradual] * (target[gradual] - d["anchor"][gradual])
        volume = np.zeros(self.count)
        signed = np.zeros(self.count)

        def trade(account, orders):
            filled = self._trade(d[f"{account}_cash"], d[f"{account}_units"],
                                 np.where(active, orders, 0.0))
            volume[:] += np.abs(filled)
            signed[:] += filled
            return filled

        trade("dumper", -np.where(shock_now, d["dump_units"], 0.0))
        overpricing = np.maximum(0.0, self.marks() / d["value"] - 1)
        trade("informed", -np.where(news_active, d["informed_share"] * d["informed_speed"] * overpricing, 0.0))
        d["trader_trade"] = trade("trader", trader_orders)
        price = self.marks()
        inventory = d["dealer_units"] - d["reference_inventory"]
        signal = 1 - price / d["value"]
        equal_exp = (d["anchor"] == d["value"]) & d["exponential"]
        signal[equal_exp] = -np.expm1(-d["impact"][equal_exp] * inventory[equal_exp])
        delayed = np.zeros(self.count)
        delayed[d["delay"] == 0] = signal[d["delay"] == 0]
        lagged = np.flatnonzero((d["delay"] > 0) & (d["history_length"] >= d["delay"]))
        delayed[lagged] = d["signals"][lagged, -d["delay"][lagged]]
        trade("buyer", d["buyer_speed"] * delayed)
        trade("noise", d["noise_scale"] * noise_orders)
        for j in range(d["present"].shape[1]):
            price = self.marks()
            cash, units, debt = d["holder_cash"][:, j], d["holder_units"][:, j], d["debt"][:, j]
            headroom = cash + (1 - d["maintenance"]) * price * units - debt
            gap = debt - cash - (1 - d["restore"]) * price * units
            restore = np.minimum(units, np.maximum(0.0, gap) / (d["restore"] * price))
            request = np.where(d["fixed_lot"], np.minimum(units, d["lot_units"]), restore)
            nonterminal = d["mode"][:, j] < 2
            request = np.where(nonterminal, np.where(headroom < -d["currency_tolerance"], request, 0.0),
                               np.where(d["terminal_liquidation"], units, 0.0))
            filled = self._trade(cash, units, -np.where(active & d["present"][:, j], request, 0.0))
            volume += np.abs(filled)
            signed += filled
            price = self.marks()
            headroom = cash + (1 - d["maintenance"]) * price * units - debt
            breach = np.where(headroom < -d["currency_tolerance"], d["breach_ticks"][:, j] + 1, 0)
            equity = cash + price * units - debt
            mode = np.where(equity < -d["currency_tolerance"], 2,
                            np.where(breach >= d["deadline"], 3, np.where(breach > 0, 1, 0)))
            update = active & d["present"][:, j] & nonterminal
            d["breach_ticks"][update, j] = breach[update]
            d["mode"][update, j] = mode[update]
        if d["signals"].shape[1]:
            d["signals"][idx, :-1] = d["signals"][idx, 1:]
            d["signals"][idx, -1] = signal[idx]
            d["history_length"][idx] = np.minimum(d["delay"][idx], d["history_length"][idx] + 1)
        d["tick"][idx] += 1
        return self.marks(), volume, signed

    def resample(self, indices):
        """Copy selected states and corresponding laws, including duplicates."""
        indices = np.asarray(indices)
        if indices.ndim != 1 or not len(indices) or indices.dtype.kind not in "iu":
            raise ValueError("resampling indices must be a nonempty integer vector")
        if np.any((indices < 0) | (indices >= self.count)):
            raise IndexError("resampling index outside batch")
        self.laws = tuple(self.laws[int(i)] for i in indices)
        self._data = {name: values[indices].copy() for name, values in self._data.items()}

    def replace(self, indices, other, source_indices=None):
        """Copy selected rows from another batch without materializing worlds.

        Holder storage grows to the right and signal storage to the left,
        preserving holder order and lag indexing. Sources may repeat and may
        come from this batch itself. Repeated destinations use the last pair.
        Unselected worlds, their laws and the source batch remain unchanged.
        """
        def checked_indices(values, count):
            values = np.asarray(values)
            if values.ndim != 1 or (values.size and values.dtype.kind not in "iu"):
                raise ValueError("replacement indices must be an integer vector")
            if np.any((values < 0) | (values >= count)):
                raise IndexError("replacement index outside batch")
            return values.astype(np.intp, copy=False)

        indices = checked_indices(indices, self.count)
        source_indices = (np.arange(len(indices)) if source_indices is None
                          else checked_indices(source_indices, other.count))
        if len(indices) != len(source_indices):
            raise ValueError("destination and source indices must have equal lengths")
        if np.any(source_indices >= other.count):
            raise IndexError("replacement index outside source batch")
        if not len(indices):
            return
        # Make repeated destinations deterministic without copying full arrays.
        if len(np.unique(indices)) != len(indices):
            _, last = np.unique(indices[::-1], return_index=True)
            keep = np.sort(len(indices) - 1 - last)
            indices, source_indices = indices[keep], source_indices[keep]
        source_laws = tuple(other.laws[int(i)] for i in source_indices)
        for name, values in self._data.items():
            source = other._data[name]
            if values.ndim == 1:
                values[indices] = source[source_indices]
                continue
            width, source_width = values.shape[1], source.shape[1]
            if source_width > width:
                padding = (source_width - width, 0) if name == "signals" else (0, source_width - width)
                values = np.pad(values, ((0, 0), padding))
                self._data[name] = values
                width = source_width
            selected = source[source_indices]
            if source_width == width:
                values[indices] = selected
            else:
                values[indices] = 0
                if source_width:
                    if name == "signals":
                        values[indices, -source_width:] = selected
                    else:
                        values[indices, :source_width] = selected
        laws = list(self.laws)
        for index, law in zip(indices, source_laws):
            laws[int(index)] = law
        self.laws = tuple(laws)

    def worlds(self):
        """Materialize the complete current scalar state for each row."""
        d = self._data
        worlds = []
        for i in range(self.count):
            accounts = {name: Account(float(d[f"{name}_cash"][i]), float(d[f"{name}_units"][i]))
                        for name in _ACCOUNTS}
            holders = tuple(Holder(Account(float(d["holder_cash"][i, j]), float(d["holder_units"][i, j])),
                                   float(d["debt"][i, j]), int(d["breach_ticks"][i, j]),
                                   _MODES[int(d["mode"][i, j])]) for j in range(d["holder_count"][i]))
            length = int(d["history_length"][i])
            signals = tuple(float(x) for x in d["signals"][i, -length:]) if length else ()
            worlds.append(World(value=float(d["value"][i]), anchor=float(d["anchor"][i]),
                                holders=holders, signals=signals, tick=int(d["tick"][i]), **accounts))
        return tuple(worlds)


def execute_trades_many(worlds, laws, draws, actions, spec):
    """Paired scalar-harness trades with independent per-world unwind stopping."""
    batch = BatchWorld(tuple(worlds), tuple(laws))
    draws = np.asarray(draws, dtype=float)
    actions = np.asarray(actions)
    if draws.ndim != 3 or draws.shape[1:] != (batch.count, 2):
        raise ValueError("draws must have shape (time, batch, 2)")
    if actions.shape != (batch.count,) or np.any(~np.isin(actions, (-1, 0, 1))):
        raise ValueError("actions must be a vector of -1, 0 or 1")
    active = actions != 0
    if np.any(active) and len(draws) < spec.horizon + 1:
        raise ValueError("not enough draws to hold and unwind")
    start_cash, start_units = batch.trader_cash.copy(), batch.trader_units.copy()
    fees, filled = np.zeros(batch.count), np.zeros(batch.count)
    for index, draw in enumerate(draws):
        if index == 0:
            orders = actions * spec.size
        elif index < spec.horizon:
            orders = np.zeros(batch.count)
        else:
            orders = start_units - batch.trader_units
            active &= np.abs(orders) > 1e-12
        if not np.any(active):
            break
        before_cash = batch.trader_cash.copy()
        batch.advance(draw[:, 0], draw[:, 1], orders, active=active)
        fees += spec.fee_bps / 10_000 * np.abs(batch.trader_cash - before_cash)
        if index == 0:
            filled = batch._data["trader_trade"].copy()
    residual = batch.trader_units - start_units
    pnl = batch.trader_cash - start_cash - fees + residual * batch.marks()
    return {"pnl": pnl, "filled": filled, "residual": residual}
