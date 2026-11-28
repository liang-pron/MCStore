"""Versioned, semantic byte-to-block mapping. Never use palette indices as bytes."""
import json
from pathlib import Path
COLORS = "white orange magenta light_blue yellow lime pink gray light_gray cyan purple blue brown green red black".split()
_names = [f"{color}_{family}" for family in ("concrete", "terracotta", "stained_glass", "wool", "glazed_terracotta") for color in COLORS]
for wood in "oak spruce birch jungle acacia dark_oak mangrove cherry pale_oak".split():
    _names.extend((f"{wood}_planks", f"{wood}_log", f"{wood}_wood", f"stripped_{wood}_log", f"stripped_{wood}_wood"))
for wood in ("crimson", "warped"):
    _names.extend((f"{wood}_planks", f"{wood}_stem", f"{wood}_hyphae", f"stripped_{wood}_stem", f"stripped_{wood}_hyphae"))
_names.extend("bamboo_planks bamboo_mosaic bamboo_block stripped_bamboo_block".split())
_names.extend("""
stone granite polished_granite diorite polished_diorite andesite polished_andesite
deepslate cobbled_deepslate polished_deepslate deepslate_bricks cracked_deepslate_bricks
deepslate_tiles cracked_deepslate_tiles chiseled_deepslate tuff polished_tuff tuff_bricks
chiseled_tuff chiseled_tuff_bricks calcite dripstone_block cobblestone mossy_cobblestone
smooth_stone stone_bricks mossy_stone_bricks cracked_stone_bricks chiseled_stone_bricks
bricks mud_bricks packed_mud sandstone chiseled_sandstone cut_sandstone smooth_sandstone
red_sandstone chiseled_red_sandstone cut_red_sandstone smooth_red_sandstone
quartz_block quartz_bricks quartz_pillar chiseled_quartz_block smooth_quartz
prismarine prismarine_bricks dark_prismarine sea_lantern end_stone end_stone_bricks
purpur_block purpur_pillar obsidian crying_obsidian netherrack nether_bricks red_nether_bricks
cracked_nether_bricks chiseled_nether_bricks basalt smooth_basalt polished_basalt
blackstone gilded_blackstone polished_blackstone polished_blackstone_bricks
cracked_polished_blackstone_bricks chiseled_polished_blackstone soul_sand soul_soil
bone_block hay_block honeycomb_block target dried_kelp_block shroomlight glowstone
iron_block gold_block diamond_block emerald_block lapis_block coal_block netherite_block
raw_iron_block raw_gold_block raw_copper_block amethyst_block iron_ore gold_ore coal_ore
diamond_ore emerald_ore lapis_ore copper_ore deepslate_iron_ore deepslate_gold_ore
deepslate_coal_ore deepslate_diamond_ore deepslate_emerald_ore deepslate_lapis_ore
deepslate_copper_ore nether_gold_ore nether_quartz_ore ancient_debris glass terracotta
waxed_copper_block waxed_exposed_copper waxed_weathered_copper waxed_oxidized_copper
waxed_cut_copper waxed_exposed_cut_copper waxed_weathered_cut_copper waxed_oxidized_cut_copper
waxed_chiseled_copper waxed_exposed_chiseled_copper waxed_weathered_chiseled_copper
waxed_oxidized_chiseled_copper
""".split())
BLOCKS = tuple(f"minecraft:{name}" for name in _names[:256])
if len(BLOCKS) != 256 or len(set(BLOCKS)) != 256:
    raise RuntimeError("stable256-v1 映射表不完整")
BLOCK_TO_BYTE = {name: index for index, name in enumerate(BLOCKS)}
PALETTE_ID = "stable256-v1"

# Freeze this ordering as part of the format. Only persistent orientation/type
# attributes carry data; target power and fluid-dependent waterlogged do not.
STATE_PALETTE_ID = "stable512-v1"
_axis_names = {name for name in BLOCKS if name.endswith(("_log", "_wood", "_stem", "_hyphae"))}
_axis_names.update("minecraft:" + name for name in (
    "bamboo_block stripped_bamboo_block deepslate quartz_pillar purpur_pillar "
    "basalt polished_basalt bone_block hay_block").split())
_facing_names = {name for name in BLOCKS if name.endswith("_glazed_terracotta")}
_defaults = {name: (("axis", "y"),) if name in _axis_names else
             (("facing", "north"),) if name in _facing_names else () for name in BLOCKS}
_states = [(name, _defaults[name]) for name in BLOCKS]
for _name in BLOCKS:
    if _name in _axis_names:
        _states.extend((_name, (("axis", axis),)) for axis in ("x", "z"))
    elif _name in _facing_names:
        _states.extend((_name, (("facing", facing),)) for facing in ("east", "south", "west"))
if len(_states) != 410:
    raise RuntimeError("512 编码的朝向状态表不完整")
_slab_names = """
stone smooth_stone cobblestone mossy_cobblestone stone_brick mossy_stone_brick
granite polished_granite diorite polished_diorite andesite polished_andesite
brick mud_brick sandstone cut_sandstone smooth_sandstone red_sandstone
cut_red_sandstone smooth_red_sandstone quartz smooth_quartz purpur end_stone_brick
prismarine prismarine_brick dark_prismarine nether_brick red_nether_brick
blackstone polished_blackstone polished_blackstone_brick cobbled_deepslate polished_deepslate
""".split()
for _slab in _slab_names:
    _name = f"minecraft:{_slab}_slab"
    _defaults[_name] = (("type", "bottom"),)
    _states.extend((_name, (("type", kind),)) for kind in ("bottom", "top", "double"))
STATES512 = tuple(_states)
if len(STATES512) != 512 or len(set(STATES512)) != 512:
    raise RuntimeError("stable512-v1 状态表不完整")
_STATE_TO_SYMBOL = {state: index for index, state in enumerate(STATES512)}

PALETTE2048_ID = "stable2048-v1"
_data = Path(__file__).with_name("data")
STATES2048 = tuple((entry["block"], tuple(sorted(entry["properties"].items())))
                   for entry in json.loads((_data / "palette2048.json").read_text(encoding="utf-8")))
_STATE2048_TO_SYMBOL = {state: index for index, state in enumerate(STATES2048)}
_defaults2048 = {name: tuple(sorted(properties.items())) for name, properties in
                 json.loads((_data / "palette2048-defaults.json").read_text(encoding="utf-8")).items()}
if len(STATES2048) != 2048 or len(_STATE2048_TO_SYMBOL) != 2048:
    raise RuntimeError("2048 状态编码表不完整")

PALETTE1024_ID = "stable1024-v1"
STATES1024 = tuple((entry["block"], tuple(sorted(entry["properties"].items())))
                   for entry in json.loads((_data / "palette1024.json").read_text(encoding="utf-8")))
_STATE1024_TO_SYMBOL = {state: index for index, state in enumerate(STATES1024)}
_defaults1024 = {name: tuple(sorted(properties.items())) for name, properties in
                 json.loads((_data / "palette1024-defaults.json").read_text(encoding="utf-8")).items()}
if len(STATES1024) != 1024 or len(_STATE1024_TO_SYMBOL) != 1024 or any(name == "minecraft:chiseled_bookshelf" for name, _ in STATES1024):
    raise RuntimeError("无方块实体1024状态编码表不完整")


def state_symbol(name: str, properties: dict | None = None, palette_id: str = STATE_PALETTE_ID) -> int | None:
    """Ignore attributes that cannot safely carry a persistent symbol."""
    defaults = (_defaults1024 if palette_id == PALETTE1024_ID else _defaults2048 if palette_id == PALETTE2048_ID else _defaults).get(name)
    if defaults is None:
        return None
    if properties is None:
        properties = {}
    if not isinstance(properties, dict):
        raise ValueError("方块属性结构损坏")
    signature = tuple((key, properties.get(key, value)) for key, value in defaults)
    if any(not isinstance(value, str) for _, value in signature):
        raise ValueError("方块属性值必须是字符串")
    return (_STATE1024_TO_SYMBOL if palette_id == PALETTE1024_ID else _STATE2048_TO_SYMBOL if palette_id == PALETTE2048_ID else _STATE_TO_SYMBOL).get((name, signature))
