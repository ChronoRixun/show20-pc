"""Local Stubs shelves, purchase receipts, and unopened pack inventory."""

import copy
import json
import random
import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET

from dd import DDRequestError, request_number, response, squad_face
from pack_types import BY_KEY, LIVE, PACK_ART_108, PRODUCTS


PACK_TYPE = 4
CHOICE_TYPE = 6
# Both IDs sit above the catalogue. The largest offer still gives a signed instance ID.
OFFER_BASE = 1_600_000_000
INSTANCE_BASE = 1_700_000_000
MAX_OFFER_ID = 0x7fffffff - (INSTANCE_BASE - OFFER_BASE)
RANDOM = random.SystemRandom()

DISABLED_REPLIES = {
    "show_shop_product.view_psn": "<response><products/><redeemables/></response>",
    "show_shop_product.redeem_all": "<response><purchases/></response>",
    "marketplace.view": '<response has_newly_completed_orders="false"><items/><dynamic_filters/>'
                        '<search_filters/></response>',
    "marketplace.view_listing": '<response><marketplace owned="0" sellable="0"/>'
                                '<items_to_sell/><items_to_buy/></response>',
    "marketplace.view_my_orders": "<response><orders/></response>",
    "marketplace.view_completed_orders": "<response><orders/></response>",
}
REFUSALS = {
    "show_shop_product.redeem": "Platform purchases and entitlements are disabled.",
    "inventory.quick_sell": "The local collection keeps all copies of each card.",
    "marketplace.submit_order": "The Marketplace is disabled.",
    "marketplace.cancel_order": "The Marketplace is disabled.",
}
SHOP_ROUTES = DISABLED_REPLIES.keys() | REFUSALS.keys() | {
    "show_shop_product.view", "show_shop_product.buy", "show_shop_product.purchase_complete",
    "inventory.view_packs", "inventory.open_pack", "inventory.check_pending_items",
    "inventory.draft_pack_open", "inventory.draft_pack_submit_picks",
    "arena_tutorial.inventory.view_packs", "arena_tutorial.inventory.open_pack",
}


def description(pack):
    if "children" in pack:
        summary = f"Adds {len(pack['children'])} unopened packs."
    elif "tiers" in pack:
        summary = f"Choose {pack['picks']} of up to {pack['offers']} player cards."
    else:
        count = len(pack["draws"])
        summary = f"Contains {count} player card{'s' if count != 1 else ''}."
    return f"{summary} {pack.get('detail', '')}".rstrip()


def instance_id(offer_id):
    return str(int(offer_id) - OFFER_BASE + INSTANCE_BASE)


def receipt(offer):
    return response(ET.Element("purchase", uuid=offer["receipt"], item_type_id=str(pack_type(offer["pack"]))))


def pack_type(pack):
    return CHOICE_TYPE if "tiers" in pack else PACK_TYPE


def add_offer(state, pack):
    offers = state.setdefault("shop", {}).setdefault("offers", {})
    next_id = OFFER_BASE + len(offers) + 1
    if next_id > MAX_OFFER_ID:
        raise DDRequestError("The native pack instance ID space is exhausted.")
    offer_id = str(next_id)
    offer = offers[offer_id] = {"pack": copy.deepcopy(pack)}
    return offer_id, offer


def grant_pack(state, pack):
    """Add an unopened pack to a profile transaction without debiting its wallet."""
    offer_id, offer = add_offer(state, pack)
    offer["receipt"] = str(uuid.uuid4())
    return instance_id(offer_id)


def player_name(text):
    return re.sub("[^a-z0-9]", "", unicodedata.normalize("NFKD", text).lower())


def matches(card, spec):
    rank = int(card.get("rank", card.get("ovr", 0)))
    rarity = int(card["rarity_id"])
    series = card.get("series", "")
    return (
        spec.get("minimum", 0) <= rank <= spec.get("maximum", 999)
        and ("rarity" not in spec or rarity in spec["rarity"])
        and ("series" not in spec or series in spec["series"])
        and (not spec.get("non_live") or series != "Live")
        and ("team" not in spec or int(card["team_id"]) == spec["team"])
        and ("batter" not in spec or (int(card["position"]) != 0) == spec["batter"])
    )


def card_attributes(card, order, quantity, is_new):
    attrs = squad_face(card, int(card["position"]), order)
    attrs.update(quantity=str(quantity), is_new=str(int(is_new)), no_sell="1",
                 type_id="0", anim_index="0", quick_sell_value="0", marketplace_best_buy="0",
                 quantity_tab_index="0", legend=card.get("i_am_legend", "0"),
                 series_year=card.get("series_year", "2020"),
                 long_position=card.get("display_position", ""), league_logo="", series_texture_name="",
                 has_augment="0", has_matchup="0", has_rank_change="0", sequence="0", seq_level="0",
                 stars="0", new_rank=card.get("rank", "0"), in_squad="0",
                 is_live_set=str(int(card.get("series") == "Live")))
    return attrs


class PackShop:
    def __init__(self, profile, log, *, art_108=False):
        self.profile = profile
        self.log = log
        self.pack_art = PACK_ART_108 if art_108 else {}
        self.pools = {}
        self.availability = {}
        self.names = {}
        self.imported = getattr(profile, "imported", {})
        for item, (card, _) in profile.catalog.items():
            name = card.get("name") or f"{card.get('first_name', '')} {card.get('last_name', '')}"
            self.names.setdefault(player_name(name), []).append(item)

    def offers(self):
        return self.profile.data.get("shop", {}).get("offers", {})

    def pack_texture(self, pack):
        return self.pack_art.get(pack.get("key"), pack["texture"])

    def available(self, pack):
        key = pack.get("key")
        if pack is not BY_KEY.get(key):
            return self.has_cards(pack)
        if key not in self.availability:
            self.availability[key] = self.has_cards(pack)
        return self.availability[key]

    def has_cards(self, pack):
        if "children" in pack:
            return all(self.child_candidates(child) for child in pack["children"])
        if "tiers" in pack:
            return bool(self.choice_tiers(pack))
        slots = self.draw_slots(pack)
        return (all(entries for entries, _, _ in slots)
                and len(set().union(*(entries for entries, _, _ in slots))) >= len(slots))

    def child_candidates(self, child):
        keys = [child] if isinstance(child, str) else child
        return [BY_KEY[key] for key in keys if "children" not in BY_KEY[key] and self.available(BY_KEY[key])]

    def pool(self, spec):
        key = json.dumps(spec, sort_keys=True)
        if key not in self.pools:
            selected = []
            if "item_options" in spec:
                for options in spec["item_options"]:
                    item = next((item for item in options if item in self.profile.catalog), None)
                    if item is not None:
                        selected.append(item)
            elif "names" in spec:
                for name in spec["names"]:
                    items = self.names.get(player_name(name), ())
                    candidates = [self.profile.catalog[item][0] for item in items
                                  if matches(self.profile.catalog[item][0], spec)]
                    if candidates:
                        card = max(candidates, key=lambda row: int(row.get("rank", 0)))
                        selected.append(card["id"])
            else:
                selected = [item for item, (card, _) in self.profile.catalog.items() if matches(card, spec)]
            if spec.get("imported"):
                # Pools for imported special cards hold only the INFERRED stand-ins.
                selected = [item for item in selected if item in self.imported]
            self.pools[key] = list(dict.fromkeys(selected))
        return self.pools[key]

    def draw_slots(self, pack):
        slots = []
        for row in pack["draws"]:
            # Pre-expansion unopened packs store just a five-element weights array.
            if isinstance(row, list):
                row = {"weights": row, "pool": LIVE}
            weights = row["weights"]
            items = self.pool(row["pool"])
            candidates = {item for item in items if weights[int(self.profile.catalog[item][0]["rarity_id"])]}
            if not candidates and "fallback" in row:
                candidates = {item for item in self.pool(row["fallback"])
                              if weights[int(self.profile.catalog[item][0]["rarity_id"])]}
            if row.get("preferred"):
                preferred = self.pool(row["preferred"])
                if not preferred:
                    preferred = self.pool(dict(row["preferred"], series=[
                        "Disc Legends", "Archived", "Finest", "Prime", "Awards", "Signature", "Future Stars",
                    ]))
            else:
                preferred = ()
            slots.append((candidates, weights, (preferred, row.get("feature_weight", 0))))
        return slots

    def choice_tiers(self, pack):
        tiers = []
        for rule in pack["tiers"]:
            primary = self.pool(rule["pool"])
            fallback = [item for item in self.pool(rule["fallback"]) if item not in primary] if rule["fallback"] else []
            if rule["weight"] > 0 and len(primary) + len(fallback) >= pack["picks"]:
                tiers.append((rule["weight"], primary, fallback))
        return tiers

    def shelf(self, params):
        products = ET.Element("products")
        if params.get("filter") != "PACKS":
            return response(products)
        state = copy.deepcopy(self.profile.data)
        offers = state.setdefault("shop", {}).setdefault("offers", {})
        active = {offer["pack"].get("key"): key for key, offer in offers.items() if "receipt" not in offer}
        added = False
        for pack in PRODUCTS:
            if not self.available(pack):
                continue
            offer_id = active.get(pack["key"])
            if offer_id is None or offers[offer_id]["pack"] != pack:
                offer_id, _ = add_offer(state, pack)
                added = True
            product = ET.SubElement(products, "product", id=offer_id, name=pack["name"],
                                    description=description(pack), texture_name=self.pack_texture(pack),
                                    cost=str(pack["cost"]), display_cost=str(pack["cost"]),
                                    time_remaining="0", timed_tab="0", purchase_limit="0", purchase_limit_used="0",
                                    purchase_limit_tab="0", quantity_remaining="2147483647", odds_valid="0")
            if pack_type(pack) == CHOICE_TYPE:
                product.set("item_type_id", str(CHOICE_TYPE))
            ET.SubElement(product, "item_exclusives")
        if added:
            self.profile.save(state)
        self.log(f"[show20] pack_shelf filter=PACKS products={len(products)}")
        return response(products)

    def buy(self, params):
        offer_id = str(request_number(params, "product_id", 0, MAX_OFFER_ID, OFFER_BASE + 1))
        quantity = request_number(params, "quantity", 0, 0x7fffffff, 1)
        offer = self.offers().get(offer_id)
        if offer is None:
            raise DDRequestError("That offer is unavailable. Refresh the pack shelf.")
        item_id = instance_id(offer_id)
        if "receipt" in offer:
            if quantity != offer.get("purchase_quantity", 1):
                raise DDRequestError("That offer has already been used for a different quantity.")
            self.log(f"[show20] pack_purchase offer={offer_id} item={item_id} stubs=0 replay=1")
            return receipt(offer)
        pack = offer["pack"]
        price = pack["cost"] * quantity
        if self.profile.wallet["stubs"] < price:
            raise DDRequestError("Not enough Stubs for this pack.")
        if not self.available(pack):
            raise DDRequestError("That pack has too few eligible local cards.")
        state = copy.deepcopy(self.profile.data)
        purchased = state["shop"]["offers"][offer_id]
        purchased["receipt"] = str(uuid.uuid4())
        purchased["purchase_quantity"] = quantity
        if "children" in pack:
            children = [self.child_candidates(child) for child in pack["children"]]
            for _ in range(quantity):
                for options in children:
                    grant_pack(state, RANDOM.choice(options))
            delivered = quantity * len(children)
        else:
            for _ in range(quantity - 1):
                grant_pack(state, pack)
            delivered = quantity
        state["wallet"]["stubs"] -= price
        self.profile.save(state)
        self.log(f"[show20] pack_purchase offer={offer_id} item={item_id} stubs={price} "
                 f"balance={state['wallet']['stubs']} replay=0")
        self.log(f"[show20] pack_delivery offer={offer_id} product={pack.get('key', 'legacy')} "
                 f"quantity={quantity} packs={delivered}")
        return receipt(purchased)

    def complete(self, params):
        key = params.get("purchase_uuid")
        if not isinstance(key, str) or not any(row.get("receipt") == key for row in self.offers().values()):
            raise DDRequestError("Unknown local pack receipt.")
        return response()

    def unopened(self, pending=False):
        items = ET.Element("items")
        for offer_id, offer in self.offers().items():
            if "receipt" not in offer or "reveal" in offer or "choice_result" in offer or "children" in offer["pack"]:
                continue
            pack = offer["pack"]
            item_id = instance_id(offer_id)
            kind = pack_type(pack)
            item = ET.SubElement(items, "item", id=item_id, item_id=item_id, type_id=str(kind),
                                 quantity="1", rarity_id="4" if kind == CHOICE_TYPE else "0", anim_index="0",
                                 item_draft_pack_id=item_id if kind == CHOICE_TYPE else "0",
                                 name=pack["name"], description=description(pack), texture_name=self.pack_texture(pack),
                                 odds_valid="0", no_sell="1", quantity_tab_index="0", is_live_set="0",
                                 has_rank_change="0", in_squad="0")
            ET.SubElement(item, "item_exclusives")
        self.log(f"[show20] pack_list pending={int(pending)} count={len(items)}")
        if pending:
            # A negative winning index keeps the rewards reader from queuing any pack as a card award.
            return response(items, ET.Element("final_result", winning_index="-1" if len(items) else "0",
                                              last_index="0", has_more="false"))
        return response(items)

    def draw(self, pack):
        slots = self.draw_slots(pack)
        selected = [""] * len(slots)
        order = sorted(range(len(slots)), key=lambda index: len(slots[index][0]))
        for slot in order:
            candidates, weights, (featured, feature_weight) = slots[slot]
            pools = [[] for _ in range(5)]
            for item in sorted(candidates.difference(selected)):
                pools[int(self.profile.catalog[item][0]["rarity_id"])].append(item)
            weights = [weight if pool else 0 for weight, pool in zip(weights, pools)]
            if not any(weights):
                raise DDRequestError("There are too few eligible local players to open this pack.")
            rarity = RANDOM.choices(range(5), weights=weights, k=1)[0]
            if rarity == 4 and featured and RANDOM.randrange(100) < feature_weight:
                featured = [item for item in featured if item in pools[rarity]]
                selected[slot] = RANDOM.choice(featured or pools[rarity])
            else:
                selected[slot] = RANDOM.choice(pools[rarity])
        return selected

    def owned(self, item, kind):
        key = str(item - INSTANCE_BASE + OFFER_BASE)
        offer = self.offers().get(key)
        if (offer is None or "receipt" not in offer or "children" in offer["pack"]
                or pack_type(offer["pack"]) != kind):
            raise DDRequestError("That pack is unavailable for this opener.")
        return key, offer

    def open(self, params, *, require_item=False):
        item = request_number(params, "item_id", 0, 0x7fffffff, 0 if require_item else INSTANCE_BASE + 1)
        if not item:
            raise DDRequestError("Select an owned pack by item ID.")
        key, offer = self.owned(item, PACK_TYPE)
        if "reveal" in offer:
            self.log(f"[show20] pack_open item={item} replay=1")
            return offer["reveal"]
        cards = self.draw(offer["pack"])
        state = copy.deepcopy(self.profile.data)
        inventory = state["inventory"]
        items = ET.Element("items")
        duplicates = 0
        for index, item_id in enumerate(cards, 1):
            card = self.profile.catalog[item_id][0]
            old_quantity = inventory.get(item_id, 0)
            inventory[item_id] = old_quantity + 1
            duplicates += int(old_quantity > 0)
            ET.SubElement(items, "item", card_attributes(card, index, old_quantity + 1, old_quantity == 0))
        revealed = response(items)
        state["shop"]["offers"][key]["reveal"] = revealed
        self.profile.save(state)
        self.log(f"[show20] pack_open item={item} cards={len(cards)} duplicates={duplicates} replay=0")
        return revealed

    def choice_xml(self, items, inventory, picks=0):
        draft = ET.Element("draft", round_current="1", round_total="1", picks_total=str(picks))
        current = ET.SubElement(draft, "picks_current")
        previous = ET.SubElement(draft, "picks_previous")
        for order, item in enumerate(items, 1):
            card = self.profile.catalog[item][0]
            owned = inventory.get(item, 0)
            attrs = card_attributes(card, order, owned + int(not picks), owned == 0)
            attrs.update(pick_index="0" if picks else "1", slot_type_name="Player")
            ET.SubElement(current if picks else previous, "item", attrs)
        return response(draft)

    def choice_open(self, params):
        item = request_number(params, "item_id", 0, 0x7fffffff, INSTANCE_BASE + 1)
        key, offer = self.owned(item, CHOICE_TYPE)
        if "choice_result" in offer:
            return offer["choice_result"]
        if "choice_open" in offer:
            self.log(f"[show20] choice_open item={item} replay=1")
            return offer["choice_open"]
        pack = offer["pack"]
        if pack.get("key") == "may-inning-henchmen":
            # Use the updated pool for packs earned before the change and still unopened.
            pack = BY_KEY["may-inning-henchmen"]
        tiers = self.choice_tiers(pack)
        if not tiers:
            raise DDRequestError("That choice pack has too few eligible local cards.")
        _, primary, fallback = RANDOM.choices(tiers, weights=[weight for weight, _, _ in tiers], k=1)[0]
        count = min(len(primary), pack["offers"])
        options = RANDOM.sample(primary, count)
        options += RANDOM.sample(fallback, min(len(fallback), pack["offers"] - count))
        reply = self.choice_xml(options, self.profile.data["inventory"], picks=pack["picks"])
        state = copy.deepcopy(self.profile.data)
        state["shop"]["offers"][key].update(choice_options=options, choice_open=reply)
        self.profile.save(state)
        self.log(f"[show20] choice_open item={item} product={pack['key']} offers={len(options)} "
                 f"picks={pack['picks']} replay=0")
        return reply

    def choice_submit(self, params):
        item = request_number(params, "item_draft_pack_id", 0, 0x7fffffff, INSTANCE_BASE + 1)
        key, offer = self.owned(item, CHOICE_TYPE)
        request_number(params, "current_round", -1, 0)
        raw = params.get("item_pick_ids")
        count = offer["pack"]["picks"]
        if (not isinstance(raw, str) or len(raw) > 11 * count - 1
                or not re.fullmatch(r"[0-9]{1,10}(?:,[0-9]{1,10})*", raw)):
            raise DDRequestError("Choose cards from the offered round.")
        picks = {str(int(value)) for value in raw.split(",")}
        if len(picks) != count or raw.count(",") != count - 1 or not picks <= set(offer.get("choice_options", ())):
            raise DDRequestError("Choose the required number of distinct offered cards.")
        if "choice_result" in offer:
            if picks != set(offer["choice_picks"]):
                raise DDRequestError("The picks for that pack have already been saved.")
            self.log(f"[show20] choice_submit item={item} replay=1")
            return offer["choice_result"]
        if not picks <= self.profile.catalog.keys():
            raise DDRequestError("The saved offers need their original card catalogue.")
        selected = [entry for entry in offer["choice_options"] if entry in picks]
        state = copy.deepcopy(self.profile.data)
        inventory = state["inventory"]
        reply = self.choice_xml(selected, inventory)
        for entry in selected:
            inventory[entry] = inventory.get(entry, 0) + 1
        state["shop"]["offers"][key].update(choice_picks=selected, choice_result=reply)
        self.profile.save(state)
        self.log(f"[show20] choice_submit item={item} picks={len(selected)} replay=0")
        return reply

    def reply(self, name, params):
        if name in DISABLED_REPLIES:
            return DISABLED_REPLIES[name]
        if name in REFUSALS:
            raise DDRequestError(REFUSALS[name])
        if name == "show_shop_product.view":
            return self.shelf(params)
        if name == "show_shop_product.buy":
            return self.buy(params)
        if name == "show_shop_product.purchase_complete":
            return self.complete(params)
        if name in ("inventory.open_pack", "arena_tutorial.inventory.open_pack"):
            return self.open(params, require_item=name.startswith("arena_tutorial."))
        if name == "inventory.draft_pack_open":
            return self.choice_open(params)
        if name == "inventory.draft_pack_submit_picks":
            return self.choice_submit(params)
        return self.unopened(pending=name == "inventory.check_pending_items")
