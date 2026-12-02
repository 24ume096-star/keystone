"""Random case generators with known ground truth.

Two phrasing pools per document type:
  DEV      - used while building the rules.
  HOLDOUT  - written separately and never used for rule development. Reported separately,
             so the headline numbers are on wording the agents were not tuned to.
Values, vendors, prices, which requirements deviate, which scope is excluded, and where the
exclusion is placed are all randomized per case, so no case can be memorized.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field

# =========================================================================== compliance
KA = [42, 50, 65, 85, 100, 150]
AMPS = [1600, 2000, 3000, 4000, 5000, 6000]
VOLTS = [("208Y/120 V", 208), ("480Y/277 V", 480), ("600 V", 600)]
NEMA = ["NEMA 1", "NEMA 1A", "NEMA 3R", "NEMA 12"]
ANSI = ["ANSI 49", "ANSI 61", "ANSI 70"]

SPEC_T = {
    "DEV": {
        "system_voltage": ["Voltage rating: {v}, 3-phase, 4-wire, 60 Hz.", "Nominal system voltage shall be {v}."],
        "sccr": ["Short-circuit current rating: not less than {k} kA symmetrical at 480 V.", "Equipment shall be braced for a minimum of {k} kA RMS symmetrical."],
        "bus_ampacity": ["Main bus: rated {a} A continuous.", "Horizontal bus rating shall be not less than {a} A."],
        "main_breaker_rating": ["Main breaker frame: {a} A, 100 percent rated.", "Main circuit breaker shall have a frame size of {a} A."],
        "interrupting_rating": ["Interrupting rating: minimum {k} kA at 480 V.", "Breakers shall have an interrupting capacity of at least {k} kA."],
        "temperature_rise": ["Temperature rise of bus shall not exceed {t} deg C.", "Temperature rise: {t} deg C maximum."],
        "warranty": ["Warranty period: not less than {y} years from Substantial Completion.", "Provide a warranty of at least {y} years."],
        "enclosure_type": ["Enclosure: {n} indoor.", "Enclosures shall be {n}."],
        "paint_finish": ["Finish: {p} gray.", "Exterior finish shall be {p} light gray."],
        "trip_functions": ["Trip units: microprocessor-based with {f} protection functions.", "Trip units shall provide {f} functions."],
        "bus_material": ["Main bus material: {m}.", "Bus bars shall be {m}."],
        "breaker_mounting": ["Main and feeder breakers: {d} mounted.", "Circuit breakers shall be {d} type."],
        "standard": ["Switchgear shall be listed and labeled per UL 1558.", "Equipment shall be UL 1558 listed."],
    },
    "HOLDOUT": {
        "system_voltage": ["Rated voltage {v} three phase four wire.", "System: {v}, 60 Hz, solidly grounded."],
        "sccr": ["Short circuit rating shall be {kfull} amperes minimum.", "SCCR: {k}kA minimum."],
        "bus_ampacity": ["Main bus ampacity shall be at least {a} amperes.", "Bus rating: {a}A."],
        "main_breaker_rating": ["Main device: {a} A frame.", "Main breaker frame size shall not be less than {a} amps."],
        "interrupting_rating": ["Interrupting rating shall be {kfull} A symmetrical minimum.", "Circuit breaker interrupting rating: {k}kAIC minimum."],
        "temperature_rise": ["Bus temperature rise: not to exceed {t} C over ambient.", "Maximum temperature rise {t} degC."],
        "warranty": ["Warranty: {months} months minimum, parts and labor.", "Manufacturer shall warrant the equipment for {y} years minimum."],
        "enclosure_type": ["Enclosure type: {n}.", "Provide {n} enclosure."],
        "paint_finish": ["Paint: {p}.", "Paint color: {p}."],
        "trip_functions": ["Trip unit protection functions: {f}.", "Electronic trip with {f} protection."],
        "bus_material": ["Bus: {m}, full capacity.", "All bus shall be {m}."],
        "breaker_mounting": ["Breakers: {d}.", "Feeder breakers shall be {d} construction."],
        "standard": ["Listing: UL 1558.", "Comply with UL 1558 and IEEE C37.20.1."],
    },
}
SUB_T = {
    "DEV": {
        "system_voltage": ["System voltage: {v}, 3-phase, 4-wire", "Rated voltage .......... {v}"],
        "sccr": ["Short-circuit current rating: {k} kA RMS symmetrical", "Bus bracing ........... {k} kA"],
        "bus_ampacity": ["Main bus rating: {a} A", "Main horizontal bus: {a} A continuous"],
        "main_breaker_rating": ["Main breaker frame: {a} A", "Main circuit breaker: {a} A frame, 100% rated"],
        "interrupting_rating": ["Interrupting rating: {k} kA at 480 V", "Breaker interrupting capacity {k} kA"],
        "temperature_rise": ["Temperature rise: {t} deg C", "Temperature rise ........ {t} C"],
        "warranty": ["Warranty: {months} months from substantial completion", "Standard warranty: {y} years"],
        "enclosure_type": ["Enclosure: {n}", "Enclosure type ......... {n}"],
        "paint_finish": ["Finish: {p} gray", "Paint: {p}"],
        "trip_functions": ["Trip unit: {f}, true RMS", "Protection functions: {f}"],
        "bus_material": ["Bus material: {m}", "Main bus bars: {m}"],
        "breaker_mounting": ["Breakers: {d}, electrically operated", "Circuit breaker mounting: {d}"],
        "standard": ["Listing: {std} listed and labeled", "Built and labeled to {std}"],
    },
    "HOLDOUT": {
        "system_voltage": ["Nominal voltage {v}", "Voltage: {v}"],
        "sccr": ["Short circuit rating {kfull} A", "Withstand rating: {k}kA"],
        "bus_ampacity": ["Bus ampacity {a}A", "Continuous current rating: {a} A"],
        "main_breaker_rating": ["Main device frame size {a}A", "Frame rating {a} amperes"],
        "interrupting_rating": ["AIC rating {k}kA", "Interrupting capacity: {kfull} A"],
        "temperature_rise": ["Temp rise {t} C", "Max. temperature rise: {t} deg C"],
        "warranty": ["Warranty period {months} months", "Guarantee: {y} years"],
        "enclosure_type": ["{n} enclosure", "Enclosure rating: {n}"],
        "paint_finish": ["Color/finish: {p}", "{p} paint finish"],
        "trip_functions": ["Electronic trip unit, {f} functions", "Trip: {f}"],
        "bus_material": ["Busbar: {m}", "Bus conductor material {m}"],
        "breaker_mounting": ["{D} circuit breakers", "Breaker construction: {d}"],
        "standard": ["Standards: {std}", "Product is {std} certified"],
    },
}
CRITICAL = {"system_voltage", "sccr", "bus_ampacity", "main_breaker_rating", "interrupting_rating", "enclosure_type",
            "trip_functions", "bus_material", "breaker_mounting", "standard"}


@dataclass
class ComplianceCase:
    spec: str
    submittal: str
    truth: dict = field(default_factory=dict)  # item ref (e.g. '2.1.C') -> (parameter, status)
    pool: str = "DEV"


def _pick_value(rng, param):
    if param == "system_voltage":
        return rng.choice(VOLTS)
    if param in ("sccr", "interrupting_rating"):
        return rng.choice(KA[2:])
    if param in ("bus_ampacity", "main_breaker_rating"):
        return rng.choice(AMPS[1:])
    if param == "temperature_rise":
        return rng.choice([55, 65])
    if param == "warranty":
        return rng.choice([2, 3, 5])
    if param == "enclosure_type":
        return rng.choice(NEMA)
    if param == "paint_finish":
        return rng.choice(ANSI)
    if param == "trip_functions":
        return "LSIG"
    if param == "bus_material":
        return "copper"
    if param == "breaker_mounting":
        return "draw-out"
    return "UL 1558"


def _deviate(rng, param, v):
    if param == "system_voltage":
        return rng.choice([x for x in VOLTS if x != v])
    if param in ("sccr", "interrupting_rating"):
        return rng.choice([k for k in KA if k < v])
    if param in ("bus_ampacity", "main_breaker_rating"):
        return rng.choice([a for a in AMPS if a < v])
    if param == "temperature_rise":
        return v + rng.choice([10, 15])
    if param == "warranty":
        return rng.choice([y for y in [1, 1.5, 2] if y < v])
    if param == "enclosure_type":
        return rng.choice([n for n in NEMA if n != v])
    if param == "paint_finish":
        return rng.choice([p for p in ANSI if p != v])
    if param == "trip_functions":
        return "LSI"
    if param == "bus_material":
        return "aluminum"
    if param == "breaker_mounting":
        return "fixed"
    return "UL 891"


def _comply(rng, param, v):
    if param in ("sccr", "interrupting_rating"):
        return rng.choice([k for k in KA if k >= v])
    if param in ("bus_ampacity", "main_breaker_rating"):
        return rng.choice([a for a in AMPS if a >= v])
    if param == "temperature_rise":
        return rng.choice([t for t in (55, 65) if t <= v])
    if param == "warranty":
        return rng.choice([y for y in (2, 3, 5) if y >= v])
    return v


def _fmt(t: str, param: str, v) -> str:
    kw = {}
    if param == "system_voltage":
        kw["v"] = v[0]
    elif param in ("sccr", "interrupting_rating"):
        kw.update(k=v, kfull=f"{v * 1000:,}")
    elif param in ("bus_ampacity", "main_breaker_rating"):
        kw["a"] = v
    elif param == "temperature_rise":
        kw["t"] = v
    elif param == "warranty":
        kw.update(y=f"{v:g}", months=f"{v * 12:g}")
    elif param == "enclosure_type":
        kw["n"] = v
    elif param == "paint_finish":
        kw["p"] = v
    elif param == "trip_functions":
        kw["f"] = v
    elif param == "bus_material":
        kw["m"] = v
    elif param == "breaker_mounting":
        kw.update(d=v, D=v.capitalize())
    else:
        kw["std"] = v
    return t.format(**kw)


def compliance_case(rng: random.Random, pool: str = "DEV") -> ComplianceCase:
    params = list(SPEC_T[pool].keys())
    rng.shuffle(params)
    chosen = params[: rng.randint(8, len(params))]
    letters = "ABCDEFGHIJKLMNOP"
    spec_lines = ["SECTION 26 23 00 - LOW-VOLTAGE SWITCHGEAR (GENERATED TEST CASE)", "", "PART 2 - PRODUCTS", "", "2.1 SWITCHGEAR"]
    sub_lines = ["GENERATED SUPPLIER (TEST) - PRODUCT DATA", ""]
    truth = {}
    n_dev = rng.randint(0, 4)
    n_miss = rng.randint(0, 3)
    roles = ["dev"] * n_dev + ["miss"] * n_miss
    roles += ["ok"] * (len(chosen) - len(roles))
    rng.shuffle(roles)
    for i, (param, role) in enumerate(zip(chosen, roles)):
        v = _pick_value(rng, param)
        spec_lines.append(f"{letters[i]}. " + _fmt(rng.choice(SPEC_T[pool][param]), param, v))
        ref = f"2.1.{letters[i]}"
        if role == "miss":
            truth[ref] = (param, "MISSING")
            continue
        sv = _deviate(rng, param, v) if role == "dev" else _comply(rng, param, v)
        truth[ref] = (param, "DEVIATES" if role == "dev" else "COMPLIES")
        sub_lines.append(_fmt(rng.choice(SUB_T[pool][param]), param, sv))
    rng.shuffle(sub_lines[2:])
    spec_lines.append("END OF SECTION")
    return ComplianceCase("\n".join(spec_lines), "\n".join(sub_lines), truth, pool)


# =========================================================================== bids
SCOPE_NAMES = {
    "factory_testing": ["factory witness testing", "witnessed factory test", "factory acceptance test (FAT)"],
    "freight": ["freight to jobsite", "freight", "shipping to site"],
    "offloading": ["offloading and rigging", "unloading and setting in place", "rigging and placement"],
    "startup": ["start-up and commissioning", "field start-up services", "commissioning support"],
    "studies": ["arc flash and coordination study", "short-circuit and coordination study", "arc flash study"],
    "spare_parts": ["spare parts", "spare breakers", "recommended spares"],
    "training": ["owner training", "operator training", "training of owner personnel"],
    "warranty": ["warranty per specification", "extended warranty", "warranty"],
    "om_manuals": ["O&M manuals", "operation and maintenance manuals", "closeout documents"],
    "seismic": ["seismic certification", "seismic certification per IBC", "OSHPD seismic certification"],
}
BID_T = {
    "DEV": {
        "incl_bullet": ["{s} - included", "{S}: included", "{S} (included)"],
        "incl_prose": ["Our price includes {s}.", "We will provide {s}.", "{S} is included."],
        "excl_list": ["{S}", "{S} (by others)", "{S} - excluded"],
        "excl_hidden": ["{S} is not included in this proposal.", "{S} by others.", "{S} shall be the responsibility of the purchaser.",
                        "Our price does not include {s}."],
        "adder": ["{S} can be furnished for an add of ${p:,}.", "Optional: {s}, add ${p:,}."],
        "base": ["Base bid: ${p:,}.00", "Lump sum price: ${p:,}", "Total net price .......... ${p:,}"],
        "lead": ["Lead time: {a}-{b} weeks after approval.", "Shipment: {a}-{b} weeks ARO."],
        "validity": ["Quotation valid for {d} days.", "Pricing valid {d} days from date of quote."],
        "escalation": ["Prices are subject to escalation at time of shipment.", "Pricing subject to metals surcharge in effect at shipment."],
        "tariff": ["Tariffs and duties will be passed through at cost.", "Any new tariffs are for the buyer's account."],
        "payment": ["Payment: {x}% with order, balance net 30.", "Terms: {x}% at order, remainder upon delivery."],
    },
    "HOLDOUT": {
        "incl_bullet": ["{S} ... Incl.", "{S} — yes, included in price", "Includes {s}"],
        "incl_prose": ["The above price covers {s}.", "{S} has been included.", "Price includes {s} as specified."],
        "excl_list": ["{S} - NIC", "{S} (not included)", "No {s}"],
        "excl_hidden": ["{S} to be furnished by the owner.", "No allowance has been made for {s}.", "{S} by purchaser.",
                        "Customer to arrange {s}.", "{S} is excluded from our scope."],
        "adder": ["{S} available at an additional ${p:,}.", "Add ${p:,} for {s} if required."],
        "base": ["Our price for the above scope is ${p:,}.", "Contract sum: ${p:,}.", "Net price, lump sum: ${p:,}"],
        "lead": ["Estimated delivery {a} to {b} weeks from release.", "Ship date approx. {a}-{b} wks after PO."],
        "validity": ["This offer remains valid {d} days.", "Offer open for acceptance for {d} days."],
        "escalation": ["Pricing will be adjusted per PPI at time of shipment.", "Copper and steel escalation applies."],
        "tariff": ["Duties enacted after bid date are to the purchaser's account.", "Tariff increases passed to buyer."],
        "payment": ["{x}% down payment due upon award.", "Progress billing: {x}% at PO, balance at shipment."],
    },
}


@dataclass
class BidCase:
    text: str
    truth: dict  # scope_id -> (status, hidden)
    base: int
    lead: tuple
    conditions: set
    pool: str = "DEV"
    adder_prices: dict = field(default_factory=dict)


def bid_case(rng: random.Random, pool: str = "DEV") -> BidCase:
    T = BID_T[pool]
    base = rng.randrange(700_000, 1_900_000, 100)
    a = rng.randint(30, 70)
    lead = (a, a + rng.choice([2, 4, 6]))
    truth, incl, excl_list, hidden, adders = {}, [], [], [], []
    for sid, names in SCOPE_NAMES.items():
        name = rng.choice(names)
        r = rng.random()
        if r < 0.5:
            truth[sid] = ("INCLUDED", False)
            incl.append(name)
        elif r < 0.68:
            truth[sid] = ("EXCLUDED", False)
            excl_list.append(name)
        elif r < 0.83:
            truth[sid] = ("EXCLUDED", True)
            hidden.append(name)
        elif r < 0.9:
            truth[sid] = ("EXCLUDED", False)
            adders.append((sid, name, rng.randrange(5_000, 90_000, 100)))
        else:
            truth[sid] = ("SILENT", False)
    conds = set(rng.sample(["validity", "escalation", "tariff", "payment"], rng.randint(1, 4)))
    cap = lambda s: s[:1].upper() + s[1:]
    fmt = rng.choice(["sectioned", "letter", "table"])
    L = ["GENERATED BIDDER (TEST CASE)", f"Quotation Q-{rng.randint(1000, 9999)}", ""]
    base_line = rng.choice(T["base"]).format(p=base)
    lead_line = rng.choice(T["lead"]).format(a=lead[0], b=lead[1])
    cond_lines = []
    for c in sorted(conds):
        cond_lines.append(rng.choice(T[c]).format(d=rng.choice([15, 30, 45, 60, 90]), x=rng.choice([10, 20, 30, 50])))
    hidden_lines = [cap(rng.choice(T["excl_hidden"]).format(s=h, S=cap(h))) for h in hidden]
    adder_lines = [rng.choice(T["adder"]).format(s=n, S=cap(n), p=p) for _, n, p in adders]
    if fmt == "sectioned":
        L += [base_line, "", "Scope of supply:"] + [f"- {rng.choice(T['incl_bullet']).format(s=i, S=cap(i))}" for i in incl]
        L += ["", "Exclusions:"] + [f"- {rng.choice(T['excl_list']).format(s=x, S=cap(x))}" for x in excl_list]
        L += ["", "Clarifications:"] + [f"{k + 1}. {t}" for k, t in enumerate(hidden_lines + adder_lines + cond_lines)]
        L += ["", "Commercial:", f"- {lead_line}"]
    elif fmt == "letter":
        L += ["Dear Purchaser,", "", "Thank you for the opportunity to quote. " + base_line]
        L += [" ".join([cap(rng.choice(T["incl_prose"]).format(s=i, S=cap(i))) for i in incl] + hidden_lines + adder_lines)]
        L += ["", lead_line, " ".join(cond_lines)]
        if excl_list:
            L += ["", "Exclusions: " + ", ".join(excl_list) + "."]
    else:
        L += ["PRICING SUMMARY", f"  Item 1  Equipment per specification ........ ${base:,}", f"  Total ........ ${base:,}", ""]
        L += ["SCOPE NOTES"] + [f"  - {rng.choice(T['incl_bullet']).format(s=i, S=cap(i))}" for i in incl]
        L += [f"  - {t}" for t in hidden_lines + adder_lines]
        L += ["", "EXCLUSIONS"] + [f"  - {rng.choice(T['excl_list']).format(s=x, S=cap(x))}" for x in excl_list]
        L += ["", "COMMERCIAL", f"  - {lead_line}"] + [f"  - {c}" for c in cond_lines]
    return BidCase("\n".join(L), truth, base, lead, conds, pool, {sid: p for sid, _, p in adders})
