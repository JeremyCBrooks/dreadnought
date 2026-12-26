"""What a trader pays: full price for new goods, less for anything part used."""

from __future__ import annotations

import pytest

from data.enemies import ENEMIES
from data.items import ITEMS, SALVAGE_ITEMS, SCANNERS, TRADE_VALUES, item_definition
from game.factories import build_item_entity
from game.trade import list_price, sale_value
from tests.conftest import make_engine

STOCK = sorted({name for enemy in ENEMIES for name in enemy.stock})
# Item field that runs down with use, and what it is when new.
WORN_BY = {"ammo": "max_ammo", "durability": "max_durability"}


def _item(name: str):
    return build_item_entity(item_definition(name))


def _use_once(item) -> bool:
    """Wear *item* by one use, as play does. False if one use would finish it or it does not wear."""
    data = item.item
    if data["type"] == "scanner":
        from game.scanner import perform_area_scan

        data["uses"] = 3
        engine = make_engine()
        assert perform_area_scan(engine, engine.player, scanner=item) is not None
        return True
    if data["type"] == "hull_repair":
        data["value"] -= 1
        return True
    for field in WORN_BY:
        if field in data:
            data[field] -= 1
            return True
    return False


@pytest.mark.parametrize("definition", [*ITEMS, *SCANNERS, *SALVAGE_ITEMS], ids=lambda d: d.name)
def test_a_new_item_sells_for_its_list_price(definition):
    assert sale_value(_item(definition.name)) == list_price(definition.name) == TRADE_VALUES[definition.name]


@pytest.mark.parametrize("name", STOCK)
def test_nothing_in_stock_can_be_used_and_swapped_for_a_new_one_for_free(name):
    item = _item(name)
    if _use_once(item):
        assert sale_value(item) < list_price(name)


def test_the_more_used_the_less_it_fetches():
    blaster = _item("Low-power Blaster")
    prices = []
    for ammo in range(blaster.item["max_ammo"], -1, -1):
        blaster.item["ammo"] = ammo
        prices.append(sale_value(blaster))
    assert prices == sorted(prices, reverse=True)


@pytest.mark.parametrize(
    ("name", "field"), [("Shotgun", "ammo"), ("Stun Baton", "durability"), ("Basic Scanner", "uses")]
)
def test_a_spent_item_is_still_worth_scrap(name, field):
    item = _item(name)
    item.item[field] = 0
    assert sale_value(item) == 1


@pytest.mark.parametrize("uses", [1, 2, 3])
def test_an_unused_scanner_does_not_give_away_how_many_scans_it_holds(uses):
    scanner = _item("Advanced Scanner")
    scanner.item["uses"] = uses
    assert sale_value(scanner) == list_price("Advanced Scanner")


def test_an_item_with_no_list_price_is_worth_one_credit():
    from game.entity import Entity

    assert sale_value(Entity(name="Odd Thing", item={"type": "junk", "value": 1})) == 1


class TestAtTheCounter:
    def _shop(self, *items):
        import random

        from data.enemies import enemy_by_name
        from game.factories import build_enemy
        from ui.trade_state import TradeState

        engine = make_engine()
        engine.player.inventory.extend(items)
        trader = build_enemy(enemy_by_name("Trader"), 6, 5, random.Random(0))
        engine.game_map.entities.append(trader)
        shop = TradeState(trader)
        engine.push_state(shop)
        return engine, trader, shop

    def test_a_used_hull_patch_does_not_pay_for_a_full_one(self):
        patch = _item("Hull Patch")
        patch.item["value"] = 1
        engine, trader, shop = self._shop(patch)
        shop.sell(engine, 0)
        shop.buy(engine, shop.stock.index("Hull Patch"))
        assert engine.player.inventory == []
        assert trader.ai_config["credit"] < list_price("Hull Patch")

    def test_the_sell_list_shows_what_the_trader_will_pay(self):
        from tests.conftest import render_collecting

        patch = _item("Hull Patch")
        patch.item["value"] = 1
        engine, trader, shop = self._shop(patch)
        printed = render_collecting(shop, engine)
        row = next(y for _, y, text, _ in printed if text.startswith("> Hull Patch"))
        prices = [
            text.strip() for _, y, text, _ in sorted(printed, key=lambda p: p[0]) if y == row and text.strip().isdigit()
        ]
        shop.sell(engine, 0)
        assert prices[0] == str(trader.ai_config["credit"])

    @pytest.mark.parametrize(
        "item_type, name", [("nav_unit", "Navigation Unit"), ("dreadnought_core", "Dreadnought Core")]
    )
    def test_what_the_mission_depends_on_is_not_for_sale(self, item_type, name):
        from game.entity import Entity

        vital = Entity(name=name, item={"type": item_type, "value": 1})
        engine, trader, shop = self._shop(vital)
        shop.sell(engine, 0)
        assert engine.player.inventory == [vital]
        assert trader.ai_config.get("credit", 0) == 0
        last = engine.message_log.messages[-1][0]
        assert name in last and "mission" in last

    def test_everything_else_beside_it_still_sells(self):
        from game.entity import Entity

        vital = Entity(name="Navigation Unit", item={"type": "nav_unit", "value": 1})
        engine, trader, shop = self._shop(vital, _item("Hull Patch"))
        shop.sell(engine, 1)
        assert engine.player.inventory == [vital]
        assert trader.ai_config["credit"] == list_price("Hull Patch")
