using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Skills: what the bot can do on its own once Claude has said what to do. Each is a coroutine for the
    /// job runner (Jobs.cs): yield a number of seconds to wait, null for the next tick; throw TaskFail to give up.
    /// Sub-skills are chained with foreach (var s in Sub(...)) yield return s;
    /// </summary>
    public partial class ClaudeBotSystem
    {
        // Walk vector per physics step: a walking player applies 1.5 / 60 (about 3.5 blocks per second).
        const float WalkSpeed = 0.025f;

        IEnumerable<object> Skill(string verb, JObject o)
        {
            if ((verb == "meal" || verb == "pie") && ((bool?)o["check"] == true || (bool?)o["recipes"] == true)) return SkillCore(verb,o);
            if (verb == "workplace" || o["workplaceSpec"] is JObject) return WorkplaceSkill(verb, o);
            return SkillCore(verb, o);
        }

        IEnumerable<object> SkillCore(string verb, JObject o)
        {
            switch (verb)
            {
                case "roadprep":
                    return RoadPreparationSkill(o);
                case "goto":
                    if (o["network"] is JObject network) return JourneySkill(network, (double?)o["near"] ?? 1.2);
                    if (o["path"] is JArray) return RecoverMovement(() => RouteSkill((JArray)o["path"], (double?)o["near"] ?? 1.2, o["route"] != null), "recorded path");
                    return RecoverMovement(() => GotoGround(o, (double?)o["near"] ?? 1.2), "goto");
                case "come":
                    return ComeSkill(PlayerArg(o));
                case "follow":
                    return FollowSkill(PlayerArg(o), (double?)o["dist"] ?? 3, (double?)o["minutes"] ?? 0);
                case "wait":
                    return WaitSkill((double?)o["sec"] ?? 5);
                case "portal":              // into a translocator and in it till it sends the bot (Portal.cs)
                    return PortalSkill(o);
                case "barter":              // sell to / buy from a game trader for rusty gears (Traders.cs)
                    return BarterSkill(o);
                case "fish":
                    return FishSkill(o);
                case "worms":               // earthworms for bait with the worm grunter (Worms.cs)
                    return WormsSkill(o);
                case "pickup":
                    return PickupSkill(What(o, "all"), (double?)o["r"] ?? 8);
                case "give":
                    return GiveSkill(PlayerArg(o), GiveList(o), o["heatRequirement"] as JObject);
                case "tell":                // walk=true to someone far (TellOrder said it is a job): walks up, then tells privately
                    return TellSkill(TellWhom(o), (string)o["text"]);
                case "beam":
                case "beams":
                    return BeamSkill(o);
                case "daub":
                    return DaubSkill(o);
                case "road":
                    return RoadSkill(o);
                case "sign":
                    return SignSkill(o);
                case "drop":
                    return DropSkill(o["slot"] != null ? ((string)o["what"] ?? (string)o["text"]) : What(o, null), (int?)o["n"] ?? 1,
                        (int?)o["slot"], (string)o["trait"]);
                case "fetch":
                    return FetchSkill(What(o, null), (int?)o["r"] ?? 16, (string)o["hand"] == "left");
                case "equip":
                    return EquipSkill(What(o, null), (string)o["hand"] == "left");
                case "unequip":
                    return UnequipSkill();
                case "store":
                    return StoreSkill(o, What(o, "all"), (int?)o["n"] ?? 9999);
                case "compact":
                    return CompactSkill(o);
                case "lookin":              // walks to stores and looks inside: how a resident gets to know them (StoreLooks.cs)
                    return LookInSkill(o);
                case "take":
                    // A piece lying on an anvil (15.10 Михаил: «наковальня не хранилище» — the anvil is no container).
                    if ((o["pos"] != null || o["x"] != null) && BlockEntityAt<BlockEntityAnvil>(TargetOf(o).AsBlockPos) != null)
                        return TakeFromAnvilSkill(o, TargetOf(o).AsBlockPos, (string)o["what"]);
                    // A place named and no what: what lies there (25.10 «Железный Брод»: Забава's hoe mold in a pile on the
                    // ground — «take pos=…» twice, «what? give what=axe…»; with what=toolmold it came at once).
                    if (o["what"] == null && o["text"] == null && (o["pos"] != null || o["x"] != null))
                        return TakeAllSkill(o);
                    return TakeSkill(o, What(o, null), (int?)o["n"] ?? 1);
                case "relocate":
                    return RelocateSkill(o);
                case "weldanvil":
                    return WeldAnvilSkill(o);
                case "chop":
                    return ChopSkill(o);
                case "till":
                    return TillSkill(o);
                case "smith":
                    return SmithMany(o);
                case "bloomery":
                    return BloomerySkill(o);
                case "helve":
                    return HelveSkill(o);
                case "mow":
                    return MowSkill(o);
                case "strip":
                    return StripSkill(o);
                case "wear":
                    return WearSkill(o);
                case "unwear":              // a worn bag off its back, its places emptied into a chest first if need be (Forestry.cs)
                    return UnwearSkill(o);
                case "craft":
                    return CraftSkill(o);
                case "stash":
                case "lean":
                    return StashSkill(o);
                case "hang":
                case "rack":
                    return HangSkill(o);
                case "transplant":
                    return TransplantSkill(o);
                case "plant":
                    return PlantSkill(o);
                case "mine":
                    return MineSkill(o);
                case "mineview":
                    return MineViewSkill(o);
                case "minestep":
                    return MineStepSkill(o);
                case "minesample":
                    return ProspectSkill(o);
                case "probepit":            // a chunk's reading in one go: stair to the rock, two galleries, three samples (ProbePit.cs)
                    return ProbePitSkill(o);
                case "spiral":              // a winding stair down round a pillar, probes on the way (Minestair.cs)
                    return SpiralSkill(o);
                case "drift":               // a gallery out of the stair (Minestair.cs)
                    return DriftSkill(o);
                case "vein":                // all the ore in sight, a way broken to it, everything picked up (Minestair.cs)
                    return VeinSkill(o);
                case "dig":
                    return DigSkill(o);
                case "descend":             // down to a place under the ground by a staircase it digs (Descend.cs)
                    return DescendSkill(o);
                case "pan":
                    return PanSkill(o);
                case "campfire":
                    return CampfireSkill(o);
                case "roast":
                    return RoastSkill(o);
                case "fireout":             // food out of a fire at any time, as a player takes it (FireOut.cs)
                    return FireOutSkill(o);
                case "meal":
                    return MealSkill(o);
                case "forage":              // berries, mushrooms, wild crops (Forage.cs)
                    return ForageSkill(o);
                case "orchard":             // fruit trees: look, pick, cuttings, planting, grafts, a site (Orchard.cs)
                    return OrchardSkill(o);
                case "ride":                // a tame mount: look, gear on/off, up, ridden somewhere, down, back where taken (Riding.cs)
                    return RideSkill(o);
                case "bush":                // berry bushes as a player sees them: look, pick into the bag (Bushes.cs)
                    return BushSkill(o);
                case "ores":                // bits of ore on the ground, remembered and picked up (Ores.cs)
                    return OresSkill(o);
                case "oredig":              // the vein under a find, down a spiral shaft (Ores.cs)
                    return OreDigSkill(o);
                case "grind":               // bread and pies (Baking.cs)
                    return GrindSkill(o);
                case "water":
                    return WaterSkill(o);
                case "liquidtake":
                    return LiquidTakeSkill(o);
                case "liquidgive":
                    return LiquidGiveSkill(o);
                case "produce":
                    return ProduceSkill(o);
                case "dough":
                    return DoughSkill(o);
                case "bake":
                    return BakeSkill(o);
                case "pie":
                    return PieSkill(o);
                case "slice":
                    return SliceSkill(o);
                case "smelt":
                    return SmeltSkill(o);
                case "casts":
                    return CastsSkill(o);
                case "build":
                case "lay":
                    return PlaceSkill(o);
                case "putdoor":             // a door from the bag into a doorway it finds, set from outside (DoorBed.cs)
                    return PutDoorSkill(o);
                case "putbed":              // a bed from the bag into a room, its head to a wall (DoorBed.cs)
                    return PutBedSkill(o);
                case "form":
                case "clay":
                    return FormSkill(o);
                case "kiln":
                    return KilnSkill(o);
                case "climb":
                    return ClimbSkill(o);
                case "steps":               // the steps it put to climb and get down: list, clean (back into the bag), keep (Steps.cs)
                    return StepsSkill(o);
                case "eat":
                    return EatSkill(o);
                case "heal":                // a poultice or a bandage on its own wound (Wounds.cs)
                    return HealSkill(o);
                case "rinse":               // rotten food out of bowls and pots: into water and back (Rinse.cs)
                case "wash":
                    return RinseSkill(o);
                case "animals":             // what lives round about, which trap and bait take it (Trapping.cs)
                    return AnimalsSkill(o);
                case "trap":
                    return TrapSkill(o);
                case "traps":
                    return TrapsSkill(o);
                case "release":
                    return ReleaseSkill(o);
                case "pittrap":             // a pit two deep with a trough in it, dug from the rim; put= sets a hen box in one (Livestock.cs)
                    return PitTrapSkill(o);
                case "pittraps":            // the pits, their troughs and who sits in them (Livestock.cs)
                    return PitTrapsSkill(o);
                case "eggs":                // the eggs of the hen boxes and the ground round about (Livestock.cs)
                    return EggsSkill(o);
                case "barrel":              // water, salt, vegetables into a barrel, sealed; taken out (Barrels.cs)
                    return BarrelSkill(o);
                case "crock":               // a meal into crocks, sealed with fat or beeswax, served into bowls (Crocks.cs)
                    return CrockSkill(o);
                case "fillet":              // a whole fish cut with a knife on the ground, as in the game (fishraw.json; GroundWork.cs)
                    if (o["what"] == null && o["text"] == null) o["what"] = "fishraw-";
                    if (o["n"] == null) o["n"] = 64;        // every whole fish of it in the bag
                    return GroundWorkSkill(o);
                case "groundwork":          // laid on the ground and worked with a tool: a soaked hide scraped (GroundWork.cs)
                case "scrape":
                    return GroundWorkSkill(o);
                case "hunt":                // a wild animal struck down and butchered (Hunting.cs)
                    return HuntSkill(o);
                case "attack":
                    return AttackSkill(o);
                case "shoot":               // a bow, a sling, a thrown spear at a creature or a mark (Ranged.cs)
                    return ShootSkill(o);
                case "retrieve":            // the arrows, stones, spears loosed, picked up where they lie (Ranged.cs)
                    return RetrieveSkill(o);
                case "lead":                // animals on the rope back into their pen through its gate (Rope.cs)
                    return LeadSkill(o);
                case "spawnpoint":
                    return SpawnPointSkill(o);
                case "quench":
                    return QuenchSkill(o);
                case "charcoal":
                    return CharcoalSkill(o);
                case "temper":
                    o["temper"] = true;
                    return QuenchSkill(o);
                case "milk":
                    return MilkSkill(o);
                case "door":                // a door or gate shut or opened by hand, any one, not only its own (Doors.cs)
                case "close":
                    return DoorSkill(o);
                case "feed":
                    return FeedSkill(o);
                case "harvest":
                    return HarvestSkill(o);
                case "sow":
                    return SowSkill(o);
                case "site":
                    return SiteSkill(o);
                case "knap":
                    return KnapSkill(o);
                case "survey":
                    return SurveySkill(o);
                case "sleep":
                    return SleepSkill(o);
                case "rest":
                    return RestSkill(o);
                case "chisel":
                case "carve":
                    return ChiselSkill(o);
                case "seq":
                    return SeqSkill(o);
                case "unstuck":             // out of a place it cannot leave on foot; tp=true: to its spawn point (Stuck.cs)
                    return UnstuckSkill(o);
            }
            throw new TaskFail("unknown order: " + verb);
        }

        static string What(JObject o, string def)
        {
            string w = (string)o["what"] ?? (string)o["text"] ?? def;
            if (w == null) throw new TaskFail("what? give what=axe (a tool kind) or what=log (part of an item code)");
            return w.Trim();
        }

        IEnumerable<object> FetchSkill(string what, int r, bool left)
        {
            foreach (object s in FetchTo(what, left, r)) yield return s;
            job.Status = "holding " + CodeOf(left ? bot.LeftHandItemSlot : bot.RightHandItemSlot) + (left ? " in the left hand" : "");
        }

        /// <summary>Into the right hand, or with hand=left into the left one (a torch, tongs, a shield).</summary>
        IEnumerable<object> EquipSkill(string what, bool left)
        {
            System.Func<ItemStack, bool> match = Matcher(what);
            // Something held in the other hand can change hands too.
            ItemSlot other = left ? bot.RightHandItemSlot : bot.LeftHandItemSlot;
            if (!other.Empty && match(other.Itemstack))
            {
                ItemStack moving = other.TakeOutWhole();
                other.MarkDirty();
                ItemStack rest = PutInBag(moving);
                if (rest != null) { other.Itemstack = rest; other.MarkDirty(); }
            }
            if (!(left ? EquipLeft(match) : Equip(match)))
            {
                // A worm grunter, a crowbar, a hacking spear: never in a bot's working hand (Items.cs PlayerOnlyInHand).
                if (!left && BagFind(st => match(st) && PlayerOnlyInHand(st)) >= 0)
                    throw new TaskFail("I cannot hold the " + what + " in my working hand: the game's code for it takes the holder for a player"
                        + " and fails every tick of my body; hand=left holds it in the other hand");
                throw new TaskFail("I have no " + what + " (" + CarriedText() + ")");
            }
            yield return 0.3;
            job.Status = "holding " + CodeOf(left ? bot.LeftHandItemSlot : bot.RightHandItemSlot) + (left ? " in the left hand" : "");
        }

        IEnumerable<object> UnequipSkill()
        {
            Unequip();
            yield return 0.3;
            job.Status = CarriedText();
        }

        /// <summary>The container an order points at (pos / x,y,z), else the nearest one (optionally holding `what`).</summary>
        BlockPos ContainerArg(JObject o, System.Func<ItemStack, bool> holding)
        {
            if (o["pos"] != null || o["x"] != null)
            {
                Vec3d v = TargetOf(o);
                var p = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
                if (InventoryAt(sapi.World.BlockAccessor.GetBlockEntity(p)) == null) throw new TaskFail("no container at " + P(p));
                return p;
            }
            BlockPos found = holding != null ? NearestContainerWith(bot.ServerPos.XYZ, 16, holding) : null;
            if (found == null && holding == null)
            {
                List<BlockPos> all = Containers(bot.ServerPos.XYZ, 16, 4);
                if (all.Count > 0) found = all[0];
            }
            if (found == null) throw new TaskFail(holding != null ? "no container nearby has that" : "no container within 16 m");
            return found;
        }

        IEnumerable<object> StoreSkill(JObject o, string what, int n)
        {
            System.Func<ItemStack, bool> match = Matcher(what);
            // keep=K: K of it stay in the bag, whatever the steps before put (18.10 e247 Богумила: «на склад: drygrass n=30»
            // is a store at the census's basket and a store into the nearest one after it, and each put 30 — 60 went, she
            // was short of her 96 again, took 32 back from the same basket, and round it went 72 times in two hours).
            if (o["keep"] != null)
            {
                int keep = Math.Max(0, (int)o["keep"]);
                int carried = CountCarried(match);
                if (carried <= keep)
                {
                    job.Status = "nothing more to put: " + carried + " left in the bag, keeping " + keep;
                    yield break;
                }
                n = Math.Min(n, carried - keep);
            }
            // A thing named goes from the hands too, as a player puts what he holds (e488); «all» keeps the tool in hand.
            bool hands = !string.IsNullOrEmpty(what) && what != "all";
            BlockPos chest = o["pos"] != null || o["x"] != null ? ContainerArg(o, null) : StoreTarget(match, hands);
            if (Locked(chest)) throw new TaskFail("the container at " + P(chest) + " is locked");
            // The cellar's store takes food only, and only once the cellar is dug and lined (15.11 «Проба»; cellarkeep.py)
            if ((sapi.World.BlockAccessor.GetBlock(chest)?.Code?.Path ?? "").StartsWith("storagevessel"))
            {
                int cellar = CellarState(chest);
                if (cellar == 0)
                    throw new TaskFail("the cellar at " + P(chest) + " is not finished (dug and lined): nothing is stored in it yet — put it in an ordinary store", "blocked");
                if (cellar == 1)
                {
                    ItemStack held = FirstCarried(match, hands);
                    if (held != null && !CellarFood(held))
                        throw new TaskFail("the cellar's store at " + P(chest) + " takes food only, not " + CodeOf(held) + ": put it in an ordinary store, or a pile by the stores", "blocked");
                    if (string.IsNullOrEmpty(what) || what == "all")
                        throw new TaskFail("the cellar's store at " + P(chest) + " takes food only: name what to put (grain, vegetables, meat…), not everything", "blocked");
                }
            }
            // Work equipment is no store (14.10 Михаил: «store what=ore-bituminouscoal pos=<the forge>» laid 16 coal into
            // the forge's workpiece slot, and every forging there then met «the forge holds another workpiece»).
            string station = sapi.World.BlockAccessor.GetBlockEntity(chest)?.GetType().Name ?? "";
            foreach (string w in new[] { "Forge", "Firepit", "Oven", "Quern", "Bloomery", "Kiln" })
                if (station.Contains(w))
                    throw new TaskFail(sapi.World.BlockAccessor.GetBlock(chest).Code.ToShortString() + " at " + P(chest) + " is no store: "
                        + "its fuel and pieces go in by the work itself (smith, quench, bake, grind, bloomery…); keep it in the bag or a chest", "blocked");
            foreach (object s in PutInto(chest, match, n, hands)) yield return s;
        }

        /// <summary>
        /// Where to put things without pos=: a store (chest, crate, basket, vessel; not a barrel, a pot or a pie) within
        /// 16 m that already holds the same and has room; else a chest, trunk or basket with room (a vessel only for food:
        /// vessels keep food); an empty crate last and only for a stack or more (14.10: three ropes, five rollers and 18
        /// spelt took a crate of 16–20 places each while every chest was full — a crate keeps one kind for good). Not a
        /// locked one.
        /// </summary>
        BlockPos StoreTarget(System.Func<ItemStack, bool> match, bool hands = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            ItemStack sample = FirstCarried(match, hands);
            if (sample == null) throw new TaskFail("nothing like that in my bag" + (hands ? " or hands" : "") + " (" + CarriedText() + ")");
            bool food = sample.Collectible.NutritionProps != null;
            int stack = Math.Max(1, sample.Collectible.MaxStackSize);
            int carried = CountCarried(st => st.Collectible == sample.Collectible);
            bool bulk = carried >= stack || (stack == 1 && carried >= 4);
            BlockPos same = null, chest = null, vessel = null, crate = null;
            foreach (BlockPos p in Containers(bot.ServerPos.XYZ, 16, 4))
            {
                BlockEntity be = ba.GetBlockEntity(p);
                if (!IsStore(be) || Locked(p) || ForeignStore(p)) continue;
                IInventory inv = ((BlockEntityContainer)be).Inventory;
                bool holds = false, room = false, empty = true;
                for (int k = 0; k < inv.Count; k++)
                {
                    ItemSlot s = inv[k];
                    if (s.Empty) { room = true; continue; }
                    empty = false;
                    if (s.Itemstack.Collectible == sample.Collectible)
                    {
                        holds = true;
                        if (s.StackSize < s.Itemstack.Collectible.MaxStackSize) room = true;
                    }
                }
                if (!room) continue;
                // A vessel by its block's code: its entity is the chests' GenericTypedContainer (storagevessel.json), so by
                // the class name it was a chest, and 20.10 12:36 Олеся's firewood went into Смоляной Бор's food vessel (e410).
                bool isCrate = be is BlockEntityCrate, isVessel = (be.Block?.Code?.Path ?? "").StartsWith("storagevessel");
                // A vessel in the village's cellar is offered for food only, and only once the cellar is finished (15.11: the cellar
                // keeps food; 13:51 Гостомысл's drygrass was sent to Зарево's cellar vessel by the failure's own hint)
                if (isVessel)
                {
                    int cs = CellarState(p);
                    if (cs == 0 || (cs == 1 && !CellarFood(sample))) continue;
                }
                if (isCrate && !empty && !holds) continue;      // a crate keeps one kind
                if (holds) { if (same == null && (!isVessel || food)) same = p; continue; }
                if (isCrate) { if (crate == null) crate = p; continue; }
                if (isVessel) { if (vessel == null) vessel = p; continue; }
                if (chest == null) chest = p;
            }
            if (same != null) return same;
            if (food && vessel != null) return vessel;
            if (chest != null) return chest;
            if (crate != null && bulk) return crate;
            if (crate != null)
                throw new TaskFail("no chest with room for " + CodeOf(sample) + " within 16 m; " + carried + " is too little for an empty crate (a crate keeps one kind for good: a stack of " + stack + " or more takes one)");
            // Room only in a food vessel, said so (26.10 «Железный Брод» Забава: pine logs, «свободно 9 из 28» on the stores'
            // line — the free places were the food vessel's, both baskets full).
            if (vessel != null)
                throw new TaskFail("no store with room for " + CodeOf(sample) + " within 16 m: chests, crates and baskets are full; "
                    + "the only room is in the food vessel at " + P(vessel) + " (vessels keep food: store pos=" + P(vessel).Replace(' ', ',')
                    + " puts it there all the same), else a new chest or crate");
            throw new TaskFail("no store with room for " + CodeOf(sample) + " within 16 m (chests, crates, baskets; vessels keep food, and a vessel in the cellar takes food only); "
                + FarStoreHint(sample)
                + "a new chest, crate or basket by the stores, or put it down in a pile by them (drop / shed) — not into the cellar");
        }

        /// <summary>
        /// The nearest store beyond StoreTarget's 16 m that would take the thing, in words, or "" (e222: Путята dug soil 35 m from
        /// the stores and `store` said «no store with room» — the crate of soil with 8 free places stood out of reach, and
        /// nothing said so).
        /// </summary>
        string FarStoreHint(ItemStack sample)
        {
            try
            {
                IBlockAccessor ba = sapi.World.BlockAccessor;
                foreach (BlockPos p in Containers(bot.ServerPos.XYZ, 80, 6))
                {
                    BlockEntity be = ba.GetBlockEntity(p);
                    if (!IsStore(be) || Locked(p) || ForeignStore(p)) continue;
                    if ((be.Block?.Code?.Path ?? "").StartsWith("storagevessel")) continue;
                    IInventory inv = ((BlockEntityContainer)be).Inventory;
                    bool holds = false, room = false, empty = true;
                    for (int k = 0; k < inv.Count; k++)
                    {
                        ItemSlot sl = inv[k];
                        if (sl.Empty) { room = true; continue; }
                        empty = false;
                        if (sl.Itemstack.Collectible == sample.Collectible)
                        {
                            holds = true;
                            if (sl.StackSize < sl.Itemstack.Collectible.MaxStackSize) room = true;
                        }
                    }
                    if (!room || (be is BlockEntityCrate && !empty && !holds)) continue;
                    double d = Math.Sqrt(bot.ServerPos.XYZ.SquareDistanceTo(p.X + 0.5, p.Y + 0.5, p.Z + 0.5));
                    return "but " + (holds ? "a store holding the same" : "a store") + " with room is " + (int)d + " m away at " + P(p)
                        + ": walk there first (go " + p.X + "," + p.Z + " or storeall), then store; ";
                }
            }
            catch (Exception) { }
            return "";
        }

        /// <summary>A container in another's claim is not the bot's store (25.10 «Железный Брод»: the trader's camp chests by
        /// the village): a claim of no player (a trader's camp), or a player's whose land the one it works for may not use.
        /// A claim that lets everyone use things, or the base player's own land, stays a store.</summary>
        bool ForeignStore(BlockPos p, string forPlayer = null)
        {
            LandClaim[] claims = sapi.World.Claims.Get(p);
            if (claims == null) return false;
            IPlayer who = PlayerByName(forPlayer ?? talkPartner);
            foreach (LandClaim c in claims)
            {
                if (c == null || c.AllowUseEveryone) continue;
                if (!PlayersClaim(c)) return true;
                if (who != null && sapi.World.Claims.TestAccess(who, p, EnumBlockAccessFlags.Use) != EnumWorldAccessResponse.Granted) return true;
            }
            return false;
        }

        BlockPos foreignFire;               // UseFirepit: the nearest fire passed by as another's (said when none else)

        /// <summary>Whose claim the cell is in (the first one), for the words.</summary>
        string ClaimOwner(BlockPos p)
        {
            LandClaim[] claims = sapi.World.Claims.Get(p);
            return claims != null && claims.Length > 0 && claims[0] != null && !string.IsNullOrEmpty(claims[0].LastKnownOwnerName)
                ? claims[0].LastKnownOwnerName : "someone";
        }

        /// <summary>A claim of a real player of this server (not a trader's camp, not a structure's).</summary>
        bool PlayersClaim(LandClaim c) => !string.IsNullOrEmpty(c.OwnedByPlayerUid) && sapi.PlayerData.GetPlayerDataByUid(c.OwnedByPlayerUid) != null;

        bool Locked(BlockPos p)
        {
            ModSystemBlockReinforcement rein = sapi.ModLoader.GetModSystem<ModSystemBlockReinforcement>();
            BlockReinforcement r = rein == null ? null : rein.GetReinforcment(p);
            return r != null && r.Locked;
        }

        /// <summary>
        /// take pos= at a loose stone, flint or ore lying on the ground (a block, not a container): broken there and into
        /// the bag, as a player takes it up (07.11 «Брод» №39: Забава's «take pos=… what=looseflints» — «no container» ×3).
        /// </summary>
        BlockPos LooseAt(JObject o)
        {
            if (o["pos"] == null && o["x"] == null) return null;
            Vec3d v = TargetOf(o);
            var p = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
            Block b = sapi.World.BlockAccessor.GetBlock(p);
            return b?.Code != null && b.Code.Path.StartsWith("loose", StringComparison.Ordinal) ? p : null;
        }

        IEnumerable<object> TakeLoose(BlockPos p)
        {
            Progress(sapi.World.BlockAccessor.GetBlock(p).Code.Path + " at " + P(p) + " lies on the ground (not a container): taken up as a player does");
            Block b = sapi.World.BlockAccessor.GetBlock(p);
            var codes = new List<string>();
            if (b.Drops != null)
                foreach (BlockDropItemStack d in b.Drops)
                    if (d?.Code != null && !codes.Contains(d.Code.Path)) codes.Add(d.Code.Path);
            var cells = new JArray();
            cells.Add(new JArray(p.X, p.Y, p.Z));        // (new JArray(JArray) would copy the cell's items, not nest it)
            foreach (object s in DigSkill(new JObject { ["cells"] = cells })) yield return s;
            string dug = job.Status;
            // what it dropped, into the bag — taken on purpose, not left as «not for a tight bag» (a stone)
            foreach (string code in codes)
                foreach (object s in PickupSkill(code, 4)) yield return s;
            job.Status = dug + (codes.Count > 0 ? "; " + job.Status : "");
        }

        IEnumerable<object> TakeSkill(JObject o, string what, int n)
        {
            BlockPos loose = LooseAt(o);
            if (loose != null)
            {
                foreach (object s in TakeLoose(loose)) yield return s;
                yield break;
            }
            System.Func<ItemStack, bool> match = Matcher(what);
            BlockPos chest = ContainerArg(o, match);
            if (Locked(chest)) throw new TaskFail("the container at " + P(chest) + " is locked");
            // What was really taken, by its codes ("turnip" also matches seeds-turnip: an agent believed it had turnips).
            Dictionary<string, int> had = CarriedCounts();
            foreach (object s in TakeFrom(chest, match, n, false)) yield return s;
            var got = new Dictionary<string, int>();
            CountNew(had, got);
            job.Status = (got.Count == 0 ? "took nothing (" + what + ")" : "took " + Summary(got)) + " from " + P(chest) + "; " + CarriedText();
        }

        /// <summary>
        /// take pos= with no what: a pile on the ground, a rack or a wall spot — everything that lies there, as a player
        /// takes up a pile; a chest or a basket with one kind of thing — that; with several kinds — not a guess: what lies
        /// there, to name. A pit kiln is a firing, not a store.
        /// </summary>
        IEnumerable<object> TakeAllSkill(JObject o)
        {
            BlockPos loose = LooseAt(o);
            if (loose != null)
            {
                foreach (object s in TakeLoose(loose)) yield return s;
                yield break;
            }
            BlockPos chest = ContainerArg(o, null);
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(chest);
            if (be is BlockEntityPitKiln) throw new TaskFail("a pit kiln at " + P(chest) + " (a firing, not a store): kiln take=true when it is fired");
            if (Locked(chest)) throw new TaskFail("the container at " + P(chest) + " is locked");
            if (ShutAway(be))
            {
                // What lies in a closed one is known by opening it: up to it, the lid, the look (its look renewed), the lid.
                foreach (object s in ReachToUse(chest)) yield return s;
                FaceTowards(new Vec3d(chest.X + 0.5, chest.Y + 0.5, chest.Z + 0.5));
                Lid(chest, true);
                yield return 0.6;
                Lid(chest, false);
                be = sapi.World.BlockAccessor.GetBlockEntity(chest);
            }
            IInventory inv = InventoryAt(be);
            var kinds = new Dictionary<string, int>();
            int total = 0;
            for (int i = 0; inv != null && i < inv.Count; i++)
            {
                if (inv[i] == null || inv[i].Empty) continue;
                string c = CodeOf(inv[i]);
                int k;
                kinds.TryGetValue(c, out k);
                kinds[c] = k + inv[i].StackSize;
                total += inv[i].StackSize;
            }
            if (total == 0) throw new TaskFail("nothing lies in the container at " + P(chest));
            bool pile = be is BlockEntityGroundStorage || be is BlockEntityToolrack;
            if (!pile && kinds.Count > 1)
                throw new TaskFail("what? at " + P(chest) + " lie: " + Summary(kinds) + " — take pos=" + P(chest).Replace(" ", ",") + " what=<code>");
            Dictionary<string, int> had = CarriedCounts();
            foreach (object s in TakeFrom(chest, st => st != null, Math.Max(1, (int?)o["n"] ?? total), false)) yield return s;
            var got = new Dictionary<string, int>();
            CountNew(had, got);
            job.Status = (got.Count == 0 ? "took nothing (it holds " + Summary(kinds) + ")" : "took " + Summary(got)) + " from " + P(chest) + "; " + CarriedText();
        }

        /// <summary>player=: a player online or another bot (by name); by default the player the bot talks with.</summary>
        string PlayerArg(JObject o)
        {
            string name = (string)o["player"] ?? talkPartner;
            if (Someone(name) == null) throw new TaskFail("no such player or bot in the world: " + (name ?? "(none given)"));
            return name;
        }

        IEnumerable<object> WaitSkill(double sec)
        {
            yield return sec;
        }

        /// <summary>
        /// goto x= z= with no y: the ground of a column not loaded yet reads 0, and the walk went for y 1 — «no path to
        /// 511728 1 511800» (Аве's meadow probes, 15.10: the probe skipped, then mowed where she stood). Near enough to walk
        /// to (as WalkTo loads its way), the column is loaded before its ground is taken.
        /// </summary>
        IEnumerable<object> GotoGround(JObject o, double near)
        {
            if (o["y"] == null && o["pos"] == null && o["player"] == null && o["x"] != null && o["z"] != null)
            {
                int x = (int)Math.Floor((double)o["x"]), z = (int)Math.Floor((double)o["z"]);
                // Its column loaded first wherever it is (up to 1 km): beyond 160 m it was not, and the height of a column
                // not loaded is 0 — 18.10 12:53 (e228) Богумила «no path found to 504739 1 515026, walking straight».
                if (HorizDist(bot.ServerPos.XYZ, new Vec3d(x + 0.5, bot.ServerPos.Y, z + 0.5)) <= 1024)
                {
                    for (int i = 0; i < 40 && LoadArea(x, z, x, z) > 0; i++) yield return 0.25;
                    for (int i = 0; i < 40 && sapi.World.BlockAccessor.GetChunkAtBlockPos(new BlockPos(x, bot.ServerPos.AsBlockPos.Y, z, 0)) == null; i++) yield return 0.25;
                }
                Vec3d at = TargetOf(o);
                if (at.Y <= 2)
                    throw new TaskFail("the ground at " + x + " " + z + " is not known from here (its land did not load): go "
                        + "nearer first (travel x,z) or give y", "not_loaded");
                string upOn;
                Vec3d beside = BesideBuiltTop(at, out upOn);
                if (beside != null)
                {
                    Progress(x + " " + z + ": the place to stand there is up on " + upOn + " (y " + (int)Math.Floor(at.Y)
                        + "), with no way up to it — to the ground beside it at " + P(beside));
                    at = beside;
                }
                foreach (object s in GotoSkill(at, near)) yield return s;
                if (beside != null)
                    job.Status += "; by " + x + " " + z + ": its top is up on " + upOn + ", one does not climb it — this is the ground beside it";
                yield break;
            }
            foreach (object s in GotoSkill(TargetOf(o), near)) yield return s;
        }

        /// <summary>
        /// goto x= z= alone whose place to stand (TargetOf: of the places in that column, the one nearest the bot's height)
        /// is the top of something built two blocks or more over the bot — a wall, a pillar, a stack — with no way up to it
        /// the pathfinder sees: the ground beside it within 2 blocks, nearest the bot, as a player told «go there» walks up
        /// to the wall and does not climb it. 17.11 «Проба», Медная Гавань (e187): Любомир's go x=49134 z=62806, the corner
        /// of his own house going up log by log — «no path to 49134 119 62806» on the top of the wall, five times in two
        /// minutes; the walk's door search meanwhile took him into the house next door and then through the gate into the
        /// chicken pen, where the last walk failed, and he believed himself locked in. A place the pathfinder reaches (a
        /// pier's deck off the shore, a loft up its stair, a tower's top up its ladder) stays the goal. Null when it is not
        /// so; upOn — what it is.
        /// </summary>
        Vec3d BesideBuiltTop(Vec3d at, out string upOn)
        {
            upOn = null;
            if (bot == null || at.Y < bot.ServerPos.Y + 1.5) return null;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var feet = new BlockPos((int)Math.Floor(at.X), (int)Math.Floor(at.Y + 0.01), (int)Math.Floor(at.Z), 0);
            if (ba.GetChunkAtBlockPos(feet) == null) return null;
            int h = 0;
            Block top = null;
            var q = feet.DownCopy();
            for (; h < 12; q.Y--)
            {
                // (A thatch roof is of the plant material too, and built: only what one walks through ends the count.)
                Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                Cuboidf[] boxes = b == null || b.Id == 0 ? null : b.GetCollisionBoxes(ba, q);
                if (boxes == null || boxes.Length == 0 || b.BlockMaterial == EnumBlockMaterial.Leaves || IsTreeLog(b) || NaturalGround(q)) break;
                if (top == null) top = b;
                h++;
            }
            if (h < 2) return null;
            BlockPos best = null;
            double bestD = double.MaxValue;
            for (int dx = -2; dx <= 2; dx++)
            {
                for (int dz = -2; dz <= 2; dz++)
                {
                    if (dx == 0 && dz == 0) continue;
                    // The highest place to stand in that column from two under the top down to the foot of the built thing.
                    for (int y = feet.Y - 2; y >= feet.Y - h - 2; y--)
                    {
                        var p = new BlockPos(feet.X + dx, y, feet.Z + dz, 0);
                        if (!Standable(p)) continue;
                        if (ba.GetBlock(p, BlockLayersAccess.Fluid).Id == 0 && !StoreUnder(p) && !ShutPocket(p))
                        {
                            double d = (dx * dx + dz * dz) * 4 + HorizDist(bot.ServerPos.XYZ, new Vec3d(p.X + 0.5, p.Y, p.Z + 0.5))
                                + Math.Abs(p.Y - bot.ServerPos.Y);
                            if (d < bestD) { bestD = d; best = p; }
                        }
                        break;
                    }
                }
            }
            if (best == null) return null;
            // Only when the pathfinder sees no way up there (the walk's own first look, WalkTo: tolerance 1).
            if (PathExists(bot.ServerPos.XYZ, at, 1)) return null;
            // Nor when a ladder leads up there (a tower's or a platform's top): WalkTo climbs it (LadderRoute).
            bool up;
            if (LadderRoute(bot.ServerPos.XYZ, at, out up) != null) return null;
            upOn = top.Code.ToShortString() + " " + h + " blocks high";
            return new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5);
        }

        IEnumerable<object> GotoSkill(Vec3d target, double near)
        {
            // A goal one cannot stand in (inside a forge, a wall, a chest; in the air over a roof): the nearest cell a
            // body stands in, as a player walks up to a thing, not into it (12.10 Михаил was sent twice into the forge's
            // cell at the workshop: «no path»). Its land loaded first: with no player near, a goal 60 m off was not loaded yet,
            // StandNear took it as it was, and the walk went for a cell in the rock under a hill (22.10 e446 Клод: a goto to
            // 512140 113 511580 under gravel to 116 — a step cut up beside it, «I am there as I see it», then «no path»; and
            // 2 m over a goal in the ground, «stuck … 2.13 m left»).
            double started = Seconds, swum0 = swum;
            if (near < 3) foreach (object s in LoadGoal(target)) yield return s;
            Vec3d by = near < 3 ? StandNear(target) : null;
            if (by != null) Progress(P(target) + " is not a place to stand: to " + P(by) + " next to it");
            // The x and z of a place on the land with a y off it (a height kept from the last place, a guess): the land of that
            // very column, as a player told «there» walks to that spot on the ground (22.10 e454 Клод: 513330 112 511290 over
            // ground at 123, «nearest it gets: 513330 123 511290, 0 m short», no path, four times in nine minutes; e451: 16:58
            // 513620 128 511365 over ground at 149).
            int ground = by == null && near < 3 ? ColumnGround(target) : NoFeet;
            if (ground != NoFeet)
            {
                by = new Vec3d(Math.Floor(target.X) + 0.5, ground, Math.Floor(target.Z) + 0.5);
                Progress(P(target) + (ground > target.Y ? " is in the ground" : " is in the air") + ": the land at "
                    + (int)Math.Floor(target.X) + " " + (int)Math.Floor(target.Z) + " is at y " + ground + " — to " + P(by));
            }
            // A store's goal: to the very cell beside it first. Within `near` of that cell the walk stopped wherever the body
            // was — the traverser's last leg runs straight at the goal, over the baskets (16.11 «Проба» after the store-tops
            // deploy: Путята «arrived at 47827.64 111.5 61005.05» on a basket, the cell beside it 2.4 m on; the next two
            // takes found him within 2.5 already and he never stepped off). That cell out of reach — as before, within `near`;
            // only with a way found to it (a walk to a cell it cannot reach builds steps or digs: StepsOver, not for this).
            if (by != null && near > 0.6 && ground == NoFeet && (StoreAt(CellAt(target)) || StoreUnder(CellAt(target)))
                && bot.ServerPos.DistanceTo(by) > 0.6 && PathExists(bot.ServerPos.XYZ, by, 0))
            {
                IEnumerator<object> close = WalkTo(by, 0.6).GetEnumerator();
                try
                {
                    while (true)
                    {
                        try
                        {
                            if (!close.MoveNext()) break;
                        }
                        catch (TaskFail)
                        {
                            break;
                        }
                        yield return close.Current;
                    }
                }
                finally
                {
                    close.Dispose();
                }
            }
            IEnumerator<object> walk = WalkTo(by ?? target, near).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!walk.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    throw WayHint(DownHint(f, target), by ?? target, started);
                }
                yield return walk.Current;
            }
            // Arrived by a store with the feet still on one: the cell beside it reached by the middle, its box over the next
            // basket's edge (sandbox «near», 16.11: at 47828.05 61004.91, the cell beside 47828 61005 right under the middle,
            // 0.5 up on the basket). A shuffle to the middle of that cell, off the store (Steps.cs CenterOn).
            if (by != null && ground == NoFeet && BodyOnStore() && HorizDist(bot.ServerPos.XYZ, by) < 2)
                foreach (object s in CenterOn(by)) yield return s;
            // «Arrived» on the rim of a hole a block deep with the goal down in it (e240, sandbox operations/oredig-rim): off the edge.
            foreach (object s in OffTheRim(by ?? target, near, new bool[1])) yield return s;
            // Down beside temporary steps of its own: back into the bag (Steps.cs).
            Vec3d arrived = bot.ServerPos.XYZ.Clone();
            foreach (object s in TidySteps()) yield return s;
            if (bot.ServerPos.DistanceTo(arrived) > 1.0) foreach (object s in WalkTo(by ?? target, near)) yield return s;
            // A block in the ground under the feet is «next to» it from above: say how to get down to it (19.10 e373: Клод
            // took «arrived … next to …» for being there and dug straight down into a pit).
            double below = bot.ServerPos.Y - target.Y;
            if (ground != NoFeet)
                job.Status = "arrived at " + P(bot.ServerPos.XYZ) + " — on the land at " + (int)Math.Floor(target.X) + " " + (int)Math.Floor(target.Z)
                    + ", y " + ground + " (the y given, " + (int)Math.Floor(target.Y) + ", was " + (ground > target.Y ? "in the ground" : "in the air")
                    + ": take y from the land, or give no y)" + (below > 3.5 ? "; to dig down to that point itself: " + DescendOrder(target) : "");
            else
                job.Status = "arrived at " + P(bot.ServerPos.XYZ) + (by != null ? " (next to " + P(target) + ", where one cannot stand)" : "")
                    + (by != null && below > 1.5 ? "; it is in the ground " + N(below) + " below me: " + DescendOrder(target) + " digs a staircase down to it" : "");
            // Swum (Swim.cs): how much of it, and whether the place is on the water (where one only swims).
            job.Status += SwumWords(swum0) + (InDeepWater() ? "; I am swimming there: the place is on the water"
                + (below > 1.5 ? ", " + N(below) + " m under its top" : "") : "");
        }

        /// <summary>
        /// The feet's y on the land of a goal's column when the goal is off it — in the ground under the land, or in the air
        /// over it — and nothing within 3 blocks is a place to stand (StandNear): the place in that column nearest the y given
        /// (Jobs.cs GroundNear: a cave under the land counts 8 farther). A goal in the ground near a bot under the land (a
        /// working, a cave) is a block to dig to, the land over it no goal.
        /// NoFeet otherwise.
        /// </summary>
        int ColumnGround(Vec3d target)
        {
            var c = new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y + 0.01), (int)Math.Floor(target.Z), 0);
            if (bot == null || sapi.World.BlockAccessor.GetChunkAtBlockPos(c) == null || Standable(c)) return NoFeet;
            if (WetGoal(target)) return NoFeet;         // on or in the water: swum to over it (WalkTo), no land to take
            int g = GroundNear(c.X, c.Z, target.Y);
            if (g == NoFeet || Math.Abs(g - c.Y) < 2) return NoFeet;
            // From under the land only a far goal is a spot on the land: a near one in the rock is a block to dig to (a working's
            // wall). 22.10 20:08 on the live server Клод in the base's cellar, a goal 85 m off 12 under open land: steps cut up
            // through the rock from the tunnel under the cellar, then up 19 to the land — a staircase out to the sky.
            if (g > c.Y && UnderLand(bot.ServerPos.AsBlockPos) && HorizDist(bot.ServerPos.XYZ, target) <= 6) return NoFeet;
            return g;
        }

        /// <summary>Rock, soil, gravel or sand over the head in the column of the feet: under the land (a working, a cave).</summary>
        bool UnderLand(BlockPos feet)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int top = ba.GetRainMapHeightAt(feet.X, feet.Z);
            for (int y = feet.Y + 2; y <= top; y++)
            {
                Block b = ba.GetBlock(new BlockPos(feet.X, y, feet.Z, 0), BlockLayersAccess.Solid);
                if (b == null || b.Id == 0) continue;
                EnumBlockMaterial m = b.BlockMaterial;
                if (m == EnumBlockMaterial.Stone || m == EnumBlockMaterial.Soil || m == EnumBlockMaterial.Gravel || m == EnumBlockMaterial.Sand
                    || m == EnumBlockMaterial.Ore) return true;
            }
            return false;
        }

        /// <summary>
        /// A walk that found no way to a place well under the feet (a cave, a seam deep down): the failure says that a
        /// staircase dug down gets there (19.10 e368: Клод asked the player to show him the way into a cave 20 under him).
        /// </summary>
        TaskFail DownHint(TaskFail f, Vec3d target)
        {
            if (bot == null || bot.ServerPos.Y - target.Y < 3 || HorizDist(bot.ServerPos.XYZ, target) > DescendMaxDist) return f;
            if ((f.Reason ?? FailReason(f.Message)) != "no_path") return f;
            return new TaskFail(f.Message + " — it lies " + (int)Math.Round(bot.ServerPos.Y - target.Y) + " below me under the ground: " + DescendOrder(target)
                + " digs a staircase down to it (rock wants a pickaxe)", f.Reason ?? "no_path");
        }

        /// <summary>
        /// A walk that found no way, told so that the next try goes round and not the same way again (22.10 e451 Клод: after
        /// «no path» east of 513640 he went east again and again, then stood 15 minutes; the failure said only «walls or a drop
        /// in between»): where the look over the land got nearest to the goal, how far short and which way the goal lies from
        /// there, and the edge of a drop that stopped the body on this walk.
        /// </summary>
        TaskFail WayHint(TaskFail f, Vec3d target, double since)
        {
            if (bot == null || (f.Reason ?? FailReason(f.Message)) != "no_path") return f;
            var says = new List<string>();
            if (edgeAt != null && edgeAtTime >= since)
                says.Add("an edge with a drop of more than four blocks stopped me at " + P(edgeAt));
            if (landMissFor != null && landMissAt >= since && HorizDist(landMissFor, target) < 1.5 && Math.Abs(landMissFor.Y - target.Y) < 1.5)
            {
                double sh = HorizDist(landMissNear, target);
                if (sh < 1.5)
                    says.Add("over the land I get to that spot only at y " + (int)landMissNear.Y + ": goto it with that y");
                else
                    says.Add("over the land I get no nearer than " + P(landMissNear) + ", " + N(sh) + " m short; the goal lies " + SideOf(landMissNear, target)
                        + " of there, past water, a drop or a ledge");
            }
            double up = target.Y - bot.ServerPos.Y;
            if (says.Count == 0 && Math.Abs(up) >= 2 && HorizDist(bot.ServerPos.XYZ, target) <= 4)
                says.Add("I stand " + N(HorizDist(bot.ServerPos.XYZ, target)) + " m off it, and it is " + (int)Math.Round(Math.Abs(up))
                    + (up > 0 ? " blocks above me: a ledge" : " blocks below me: a drop"));
            if (says.Count == 0) return f;
            return new TaskFail(f.Message + " — " + string.Join("; ", says.ToArray()) + ". Go round: a point off to one side of there, or from another "
                + "side altogether, or down or up with steps (descend); the same goto again finds the same", f.Reason ?? "no_path");
        }

        static string SideOf(Vec3d from, Vec3d to)
        {
            string[] sides = { "east", "south-east", "south", "south-west", "west", "north-west", "north", "north-east" };
            int i = (int)Math.Round(Math.Atan2(to.Z - from.Z, to.X - from.X) / (Math.PI / 4));       // +X east, +Z south
            return sides[(i + 8) % 8];
        }

        /// <summary>The goal's chunk loaded (within 1 km, as GotoGround loads a column), up to 20 s: nothing is known of it before.</summary>
        IEnumerable<object> LoadGoal(Vec3d target)
        {
            var c = new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y + 0.01), (int)Math.Floor(target.Z), 0);
            if (sapi.World.BlockAccessor.GetChunkAtBlockPos(c) != null || HorizDist(bot.ServerPos.XYZ, target) > 1024) yield break;
            for (int i = 0; i < 40 && LoadArea(c.X, c.Z, c.X, c.Z) > 0; i++) yield return 0.25;
            for (int i = 0; i < 40 && sapi.World.BlockAccessor.GetChunkAtBlockPos(c) == null; i++) yield return 0.25;
        }

        /// <summary>
        /// The cell nearest to a goal one cannot stand in (solid, or nothing firm under it) where a body stands, within
        /// 3 blocks (Stuck.cs StandNear); null when the goal is fine as it is, not loaded, or nothing near will do. A store
        /// (a basket's cell, low enough to stand in; the top of a vessel) is no place to stand by it (StoreTops.cs): none
        /// within 3, then within 6; none there either — a TaskFail, not null (null is «the goal is fine», and the walk went for
        /// the store's top).
        /// </summary>
        Vec3d StandNear(Vec3d target)
        {
            var c = new BlockPos((int)Math.Floor(target.X), (int)Math.Floor(target.Y + 0.01), (int)Math.Floor(target.Z), 0);
            if (sapi.World.BlockAccessor.GetChunkAtBlockPos(c) == null) return null;
            bool store = StoreUnder(c) || StoreAt(c);
            if (Standable(c) && !store) return null;
            BlockPos best = StandNear(c.X, c.Y, c.Z, 3, false);
            if (best == null && store) best = StandNear(c.X, c.Y, c.Z, 6, false);
            if (best == null && store)
                throw new TaskFail("no place to stand by the store at " + P(c) + " within 6 blocks: stores or walls all round it, and "
                    + "one does not climb onto a store to reach another (move a store aside, or take from one at its edge)", "no_stand");
            return best == null ? null : new Vec3d(best.X + 0.5, best.Y, best.Z + 0.5);
        }

        /// <summary>
        /// goto path=[[x,y,z],...]: a route Claude worked out (a house the pathfinder gets lost in: carved walls,
        /// doors one after another), walked point by point, doors on the way opened as usual.
        /// </summary>
        IEnumerable<object> RouteSkill(JArray path, double near, bool recorded = false)
        {
            int i = 0, straight = 0;
            foreach (JToken t in path)
            {
                var a = t as JArray;
                if (a == null || a.Count < 3) throw new TaskFail("path=[[x,y,z],...]");
                var p = new Vec3d((double)a[0], (double)a[1], (double)a[2]);
                bool last = ++i == path.Count;
                Progress("to point " + i + " of " + path.Count + ": " + P(p));
                // A point on the way is a guide, not a goal: close enough to it counts, then on to the next.
                string fail = null, reason = null;
                using (IEnumerator<object> walk = WalkTo(p, last ? near : 1.5).GetEnumerator())
                {
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            fail = f.Message;
                            reason = f.Reason;
                            break;
                        }
                        yield return walk.Current;
                    }
                }
                // A recorded route (routes.py: someone walked it) goes where the pathfinder will not: carved steps up out of
                // the cellar, an edge a block high. The next point close by and the line to it walkable — straight to it,
                // a jump at a step, as a player walks it (12.10 the cellar under the workshop: no path up for any bot).
                if (fail != null && (reason ?? FailReason(fail)) == "no_path" && recorded && HorizDist(bot.ServerPos.XYZ, p) <= 3.2 && p.Y - bot.ServerPos.Y <= 1.3
                    && p.Y - bot.ServerPos.Y >= -3.5 && StraightWalkable(bot.ServerPos.XYZ, p))
                {
                    var ok = new bool[1];
                    foreach (object s in StepUpTo(p, ok)) yield return s;
                    if (ok[0])
                    {
                        straight++;
                        fail = null;
                    }
                }
                if (fail != null && (last || bot.ServerPos.DistanceTo(p) > 3.5)) throw new TaskFail("point " + i + ": " + fail, reason);
            }
            job.Status = "arrived at " + P(bot.ServerPos.XYZ) + " by " + path.Count + " points"
                + (straight > 0 ? " (" + straight + " of them straight over steps)" : "");
        }

        /// <summary>
        /// Straight to a point a step or two off (no path the pathfinder knows: carved steps, a block-high edge): forward,
        /// a jump while the point is higher and the feet are on the ground, as a player walks up stairs. ok[0] — got there.
        /// </summary>
        IEnumerable<object> StepUpTo(Vec3d to, bool[] ok)
        {
            TakeControls();
            double until = Seconds + 4;
            try
            {
                while (Seconds < until && (HorizDist(bot.ServerPos.XYZ, to) > 0.45 || bot.ServerPos.Y < to.Y - 0.35))
                {
                    EntityControls c = bot.ServerControls;
                    double dx = to.X - bot.ServerPos.X, dz = to.Z - bot.ServerPos.Z, len = Math.Sqrt(dx * dx + dz * dz);
                    if (len > 0.01)
                    {
                        dx /= len;
                        dz /= len;
                        bot.ServerPos.Yaw = (float)Math.Atan2(dx, dz);
                    }
                    double speed = len > 0.45 ? WalkSpeed * 0.7 : 0;
                    c.Forward = speed > 0;
                    c.WalkVector.Set(dx * speed, 0, dz * speed);
                    c.Jump = to.Y - bot.ServerPos.Y > 0.55 && bot.OnGround;
                    yield return null;
                }
            }
            finally
            {
                ReleaseControls();
            }
            ok[0] = HorizDist(bot.ServerPos.XYZ, to) <= 0.9 && Math.Abs(bot.ServerPos.Y - to.Y) <= 0.75;
        }

        IEnumerable<object> ComeSkill(string player)
        {
            Entity who = Someone(player);
            if (who == null) throw new TaskFail(player + " is gone");
            // Where they are when the walk ends, not where they were at its start: the one called for walks on meanwhile, and
            // a walk over the land ends at its last point — on to them again while each walk brings it nearer, else said
            // how far (19.10 16:24 e360: Вышата's come ended «next to Богумила» 188 m from her; she told her «я рядом»).
            double was = double.MaxValue;
            for (int leg = 1; ; leg++)
            {
                foreach (object s in WalkTo(who.ServerPos.XYZ, 2.0)) yield return s;
                who = Someone(player);
                if (who == null) throw new TaskFail(player + " is gone");
                double d = bot.ServerPos.DistanceTo(who.ServerPos.XYZ);
                if (d <= ComeNear) break;
                if (leg >= 4 || d > was - 2)
                    throw new TaskFail(string.Format("did not get to {0}: {1:0} m from them now, at {2} ({3}){4}", NameOf(who), d,
                        P(bot.ServerPos.XYZ), leg == 1 ? "the walk ended there" : leg + " walks after them",
                        d > was - 2 ? "; no nearer than the walk before" : "; they keep moving"));
                was = d;
                Progress(NameOf(who) + " is " + (int)d + " m off now: on to " + P(who.ServerPos.XYZ));
            }
            Attend(who, 15);
            FaceTowards(who.ServerPos.XYZ.Add(0, who.LocalEyePos.Y, 0));
            job.Status = "next to " + NameOf(who);
        }

        const double ComeNear = 4.0;        // `come` is done within this of the one called for (its walk ends within 2)

        IEnumerable<object> FollowSkill(string player, double keep, double minutes = 0)
        {
            job.Status = "following " + player;
            bool walking = false, stuck = false, noPath = false;
            double retarget = 0, lastCheck = Seconds;
            // minutes > 0: followed so long, then done (07.11 «Железный Брод» №44: Велимир's soul said «follow» and went quiet,
            // the body walked after Милава for 20 min and his occupation waited behind the order). 0: till stopped (a player's
            // companion).
            double until = minutes > 0 ? Seconds + minutes * 60 : double.MaxValue;
            Vec3d checkPos = bot.ServerPos.XYZ;
            int stalls = 0, walkFails = 0;
            try
            {
                while (true)
                {
                    Entity who = Someone(player);           // a player or another bot
                    if (who == null) throw new TaskFail(player + " is gone");
                    if (Seconds >= until)
                    {
                        job.Status = "followed " + player + " for " + minutes.ToString("0.#") + " min, now " + N(who.ServerPos.XYZ.DistanceTo(bot.ServerPos.XYZ)) + " m off";
                        yield break;
                    }
                    Vec3d at = who.ServerPos.XYZ;
                    double d = at.DistanceTo(bot.ServerPos.XYZ);
                    if (d > keep + 1.5 && (Seconds >= retarget || stuck))
                    {
                        float speed = WalkSpeed * (d > 10 ? 1.6f : 1f);
                        // As a player finds a way round a fence or a carved wall: the pathfinder's way, worked out
                        // anew every couple of seconds as the player moves on; straight at them only when it finds none.
                        stuck = false;
                        // With room to spare (Paths.cs); the loop stops the walk once within `keep`.
                        noPath = !NavigateRoomy(at, speed, () => { }, () => stuck = true, Math.Max(1, (int)keep));
                        if (noPath)
                        {
                            // No way round as the pathfinder sees it: straight at the player only over open ground;
                            // else stand and look again in a moment rather than walk into a wall.
                            noPath = false;
                            if (InDeepWater() || StraightWalkable(bot.ServerPos.XYZ, at))
                                bot.wppathTraverser.WalkTowards(at, speed, (float)keep, () => { }, () => stuck = true);
                            else bot.wppathTraverser.Stop();
                        }
                        if (!walking) StartWalkAnim();
                        walking = true;
                        retarget = Seconds + 2;
                    }
                    else if (d <= keep && walking)
                    {
                        bot.wppathTraverser.Stop();
                        StopWalkAnim();
                        walking = false;
                        stalls = 0;
                    }
                    // Not getting anywhere for a while: a shut door in between (thin doors look open to the pathfinder).
                    if (walking && Seconds - lastCheck >= 1.5)
                    {
                        bool stalled = bot.ServerPos.XYZ.DistanceTo(checkPos) < 0.3;
                        checkPos = bot.ServerPos.XYZ;
                        lastCheck = Seconds;
                        if (!stalled) stalls = 0;
                        else if (++stalls >= 2)
                        {
                            stalls = 0;
                            BlockPos door, from, to;
                            int tol = Math.Max(1, (int)keep);
                            if (DoorOnPath(bot.ServerPos.XYZ, at, tol, out door, out from, out to) || FindDoorWay(bot.ServerPos.XYZ, at, tol, out door, out from, out to))
                            {
                                bot.wppathTraverser.Stop();
                                IEnumerator<object> go = ThroughDoor(door, from, to).GetEnumerator();
                                while (true)
                                {
                                    try
                                    {
                                        if (!go.MoveNext()) break;
                                    }
                                    catch (TaskFail)
                                    {
                                        break;
                                    }
                                    yield return go.Current;
                                }
                            }
                            else
                            {
                                // No door: the pathfinder's way runs into a wall (a ledge, a slope it misjudges) — the bot's own
                                // walk, with its steps back and ways found itself, as `goto` walks (20.10 lab: Агафья, following
                                // Борислав, pressed into a wall 36 m from him for twelve minutes). Twice in vain: the soul is told
                                // there is no way on foot, not left pressing on.
                                bot.wppathTraverser.Stop();
                                string fail = null;
                                IEnumerator<object> go = WalkTo(at, keep + 1).GetEnumerator();
                                while (true)
                                {
                                    if (Seconds >= until)
                                    {
                                        bot.wppathTraverser.Stop();
                                        break;              // its minutes are over: the loop's top says so
                                    }
                                    try
                                    {
                                        if (!go.MoveNext()) break;
                                    }
                                    catch (TaskFail f)
                                    {
                                        fail = f.Message;
                                        break;
                                    }
                                    yield return go.Current;
                                }
                                if (fail == null) walkFails = 0;
                                else if (++walkFails >= 2) throw new TaskFail("no way to " + player + " on foot: " + fail);
                                else Progress("caught on the way to " + player + ": " + fail);
                                checkPos = bot.ServerPos.XYZ;
                                lastCheck = Seconds;
                            }
                            retarget = 0;
                        }
                    }
                    if (!walking) FaceTowards(at.Add(0, who.LocalEyePos.Y, 0));
                    yield return 0.25;
                }
            }
            finally
            {
                bot?.wppathTraverser.Stop();
                StopWalkAnim();
            }
        }

        /// <summary>
        /// Walks until within `near` of the target. When the pathfinder sees no way (a closed door or gate in
        /// between counts as a wall for it), the bot goes through a door or gate first (Doors.cs).
        /// </summary>
        sealed class WalkTimedOut : TaskFail
        {
            public WalkTimedOut(string message) : base(message) { }
        }

        IEnumerable<object> WalkTo(Vec3d target, double near, double timeout = 0)
        {
            if (bot.ServerPos.DistanceTo(target) <= near) yield break;
            // With no player near only the bot's own few chunks are loaded and the pathfinder sees nothing beyond
            // them: the stretch to the target is loaded first, as a player's view would load it.
            if (HorizDist(bot.ServerPos.XYZ, target) <= 160)
            {
                int x1 = (int)Math.Min(bot.ServerPos.X, target.X) - 16, x2 = (int)Math.Max(bot.ServerPos.X, target.X) + 16;
                int z1 = (int)Math.Min(bot.ServerPos.Z, target.Z) - 16, z2 = (int)Math.Max(bot.ServerPos.Z, target.Z) + 16;
                for (int i = 0; i < 40 && LoadArea(x1, z1, x2, z2) > 0; i++) yield return 0.25;
            }
            // Not down into a hollow with no way out on foot, short of the blocks to climb out again (Pits.cs IntoHollow; 26.10
            // Железный Брод: Ратмир and Забава in the sinkhole by the village, neither got out).
            string hollow = IntoHollow(target);
            if (hollow != null) throw new TaskFail(hollow, "hazard");
            // Not into a pen held by a beast not to go near (angry, or it struck a resident lately), nor up to one in open country
            // (Beasts.cs; e186 17.11 «Проба»: a wild ewe in the hens' pen killed Евдокия twice in a minute) — the hunt and the
            // body's fight go on their own terms.
            string beastAt = BeastAtGoal(target);
            if (beastAt != null) throw new TaskFail(beastAt, "hazard");
            // A place under the water's top (a pond's floor, a block in it): where one swims over it — the search walks the
            // water's top as a floor and never ends down in it (25.10 eng-voda; 19.10 the pond of Смоляной Бор, «no path»).
            bool wetGoal = WetGoal(target);
            if (wetGoal)
            {
                int top = WaterTop((int)Math.Floor(target.X), (int)Math.Floor(target.Y + 0.01), (int)Math.Floor(target.Z));
                if (top != NoFeet && Math.Floor(target.Y + 0.01) < top) target = new Vec3d(target.X, top + 1, target.Z);
            }
            // In deep water the pathfinder starts under the surface and finds nothing: swim ashore (or there) first.
            if (InDeepWater())
            {
                foreach (object s in SwimTo(target, near, 60 + HorizDist(bot.ServerPos.XYZ, target) * 2)) yield return s;
                if (bot.ServerPos.DistanceTo(target) <= near + 0.25) yield break;
                if (wetGoal && InDeepWater() && HorizDist(bot.ServerPos.XYZ, target) <= Math.Max(near, 1.0)) yield break;   // over it, swimming
            }
            // Down from where it climbed on a pillar of its own: down the pillar, taking it back (Steps.cs).
            foreach (object s in DownOwnPillar(target)) yield return s;
            // Off a bookshelf, a chest or a table it stands on: no search starts from there (Stuck.cs).
            foreach (object s in StepOffFurniture(new bool[1])) yield return s;
            if (bot.ServerPos.DistanceTo(target) <= near) yield break;
            int tolerance = Math.Max(1, (int)Math.Floor(near));
            BlockPos door, from, to;
            bool usedDoor = false;
            // With no way, each search below goes through all its nodes and can take much of a tick (Doors.cs, Search): the
            // walk does them one tick at a time, so the server keeps ticking for everyone else in between.
            bool far = bot.ServerPos.DistanceTo(target) > 2.5;
            bool way = !far || PathExists(bot.ServerPos.XYZ, target, tolerance);
            if (!way) yield return null;
            // Down in a hole with no way out on foot, or buried in gravel: out of it first (Pits.cs), then the way again.
            if (!way && InHole())
            {
                var did = new int[2];
                foreach (object s in ClimbOut(target, did)) yield return s;
                if (did[0] + did[1] > 0)
                {
                    if (bot.ServerPos.DistanceTo(target) <= near) yield break;
                    far = bot.ServerPos.DistanceTo(target) > 2.5;
                    way = !far || PathExists(bot.ServerPos.XYZ, target, tolerance);
                    if (!way) yield return null;
                }
            }
            // Another level with no walk to it: a ladder up or down, if one joins the two.
            if (!way && Math.Abs(target.Y - bot.ServerPos.Y) >= 2)
            {
                bool up;
                Ladder l = LadderRoute(bot.ServerPos.XYZ, target, out up);
                yield return null;
                if (l != null)
                {
                    foreach (object s in Climb(l, up)) yield return s;
                    if (bot.ServerPos.DistanceTo(target) <= near) yield break;
                    far = bot.ServerPos.DistanceTo(target) > 2.5;
                    way = !far || PathExists(bot.ServerPos.XYZ, target, tolerance);
                    if (!way) yield return null;
                }
            }
            if (!way && far && FindDoorWay(bot.ServerPos.XYZ, target, tolerance, out door, out from, out to))
            {
                usedDoor = true;
                foreach (object s in PassDoor(door, from, to)) yield return s;
            }
            else if (!way)
            {
                yield return null;
                // Not a step from here as the land and the walk see it — on a pine's boughs by a cliff, in a notch (19.10
                // e391 Вышата: all eight hops of a travel «no way over the land … 1 places looked over»): out of there first,
                // as a player climbs off, then the walk anew from where it got to (Pits.cs).
                var outOf = new bool[1];
                foreach (object s in WalkOutOfPocket(target, near, timeout, outOf)) yield return s;
                if (outOf[0]) yield break;
                // Far, and no way the pathfinder sees: the way over the land, hop by hop (Routes.cs).
                if (routeDepth == 0 && HorizDist(bot.ServerPos.XYZ, target) > 24)
                {
                    var walked = new bool[1];
                    foreach (object s in WalkLandRoute(target, near, timeout, walked)) yield return s;
                    if (walked[0]) yield break;
                }
                // A ledge to climb or a drop to get down that no walk takes: steps from the bag, as a player builds them
                // (Steps.cs), then the walk from past them.
                var over = new bool[1];
                foreach (object s in StepsOver(target, near, over)) yield return s;
                if (over[0])
                {
                    if (bot.ServerPos.DistanceTo(target) <= near) yield break;
                    foreach (object s in WalkTo(target, near, timeout)) yield return s;
                    yield break;
                }
            }
            // A thin shut door on the way (after a gate too): open it, as a player would.
            if (DoorOnPath(bot.ServerPos.XYZ, target, tolerance, out door, out from, out to))
            {
                usedDoor = true;
                foreach (object s in PassDoor(door, from, to)) yield return s;
            }
            // Stuck all the same (pressed into a fence, the pathfinder sees a way that is not there): try a door once.
            string stuck = null;
            using (IEnumerator<object> walk = WalkPlain(target, near, timeout).GetEnumerator())
            {
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        // Expiry is not a wall: retargeting callers must not detour into an unrelated house.
                        if (f is WalkTimedOut) throw;
                        stuck = f.Message;
                        break;
                    }
                    yield return walk.Current;
                }
            }
            if (stuck == null) yield break;
            // Fell into water on the way (or the way led through it): swim on, then walk the rest.
            if (InDeepWater())
            {
                foreach (object s in SwimTo(target, near, 60 + HorizDist(bot.ServerPos.XYZ, target) * 2)) yield return s;
                if (wetGoal && InDeepWater() && HorizDist(bot.ServerPos.XYZ, target) <= Math.Max(near, 1.0)) yield break;   // over it, swimming
                foreach (object s in WalkPlain(target, near, timeout)) yield return s;
                yield break;
            }
            if (!usedDoor && FindDoorWay(bot.ServerPos.XYZ, target, tolerance, out door, out from, out to))
            {
                foreach (object s in PassDoor(door, from, to)) yield return s;
                foreach (object s in WalkPlain(target, near, timeout)) yield return s;
                yield break;
            }
            // The search's way was no step the body takes — up under a bough (Paths.cs StepUnderCeiling): out of the pocket
            // first (e391: on the block put under the feet, under the pine's bough).
            var pocketOut = new bool[1];
            foreach (object s in WalkOutOfPocket(target, near, timeout, pocketOut)) yield return s;
            if (pocketOut[0]) yield break;
            // Far: the way over the land, hop by hop (Routes.cs) — the pathfinder's way was one the body does not take.
            if (routeDepth == 0 && HorizDist(bot.ServerPos.XYZ, target) > 24)
            {
                var walked = new bool[1];
                foreach (object s in WalkLandRoute(target, near, timeout, walked)) yield return s;
                if (walked[0]) yield break;
            }
            // Stuck on a way the body does not take (a ledge too high, a drop too deep): steps from the bag, or a way of
            // its own on foot (Steps.cs), then the rest.
            var past = new bool[1];
            foreach (object s in StepsOver(target, near, past)) yield return s;
            if (!past[0]) throw new TaskFail(stuck + PenNote());
            if (bot.ServerPos.DistanceTo(target) <= near) yield break;
            foreach (object s in WalkTo(target, near, timeout)) yield return s;
        }

        /// <summary>
        /// Walks until within `near` of the target: along an A* path with room to spare (Paths.cs), straight ahead
        /// when no path is found and the line is open. Caught on something, it steps back and looks for a way again
        /// (twice); fails when stuck all the same or making no progress.
        /// </summary>
        IEnumerable<object> WalkPlain(Vec3d target, double near, double timeout = 0, BlockPos notDoor = null)
        {
            double d0 = bot.ServerPos.DistanceTo(target);
            if (d0 <= near) yield break;
            bool done = false, stuck = false, straight = false;
            int tolerance = Math.Max(0, (int)Math.Floor(near));
            bool found = NavigateRoomy(target, WalkSpeed, () => done = true, () => stuck = true, tolerance);
            // Down in a hole with no way out, or buried in gravel that slid in: out of it first, as a player climbs out (Pits.cs).
            if (!found && InHole())
            {
                var did = new int[2];
                foreach (object s in ClimbOut(target, did)) yield return s;
                if (did[0] + did[1] > 0)
                {
                    done = stuck = false;
                    found = NavigateRoomy(target, WalkSpeed, () => done = true, () => stuck = true, tolerance);
                }
            }
            if (!found)
            {
                // No path as the pathfinder sees it. Straight on only where that can work (open ground on the way,
                // water, ground not loaded yet); with walls or a drop in between, say so instead of walking into them.
                if (!InDeepWater() && sapi.World.BlockAccessor.GetChunkAtBlockPos(new BlockPos((int)target.X, (int)target.Y, (int)target.Z, 0)) != null
                    && !StraightWalkable(bot.ServerPos.XYZ, target))
                {
                    throw new TaskFail("no path to " + P(target) + " (walls or a drop in between: a route of points, goto path=[[x,y,z],...], or someone to lead the way)"
                        + FarWords(target));
                }
                done = false;
                straight = true;
                bot.wppathTraverser.WalkTowards(target, WalkSpeed, (float)near, () => done = true, () => stuck = true);
                Progress("no path found to " + P(target) + ", walking straight");
            }
            StartWalkAnim();
            double start = BodySeconds, lastGain = BodySeconds, best = d0, stallCheck = BodySeconds, doorCheck = 0, caveCheck = 0;
            double startY = bot.ServerPos.Y;
            bool skyAtStart = straight && OpenAbove(StepStart() ?? BodyFeet());
            Vec3d stallPos = bot.ServerPos.XYZ.Clone();
            int retries = 0, doorsPassed = 0, jumpsOut = 0, snowCleared = 0, holeTries = 0, doorsShut = 0;
            // Progress is counted along the way found, not as the crow flies: a way round a yard's fence, a hut, a ravine
            // first leads away from the goal (12.10: from Тихон's door to a point 5.5 m east the way went round the
            // fence, 17 m off — after 8 s «cannot get closer», and so half of Ждана's long walks broke).
            object pathRef;
            double left = PathLeft(out pathRef), bestLeft = left;
            object bestPath = pathRef;
            bool autoTimeout = timeout <= 0;
            if (autoTimeout) timeout = 15 + Math.Max(d0, left) * 1.5;
            try
            {
                while (true)
                {
                    double d = bot.ServerPos.DistanceTo(target);
                    if (done || d <= near + 0.25) break;
                    // A shut door just ahead (it may have been shut after the way was planned): through it first, as a
                    // player looks at a door right before walking through it (Paths.cs).
                    if (Seconds >= doorCheck)
                    {
                        doorCheck = Seconds + 0.3;
                        BlockPos door, dFrom, dTo;
                        // Not the door this walk is a step of (ThroughDoor walking up to it, notDoor): taken again from here,
                        // it walked up to it again, before a single tick, till the stack ran out (15.11 15:44 «Проба»: Ульяна
                        // at the storehouse's door-crude 47817 111 61022, «lining up with the doorway» 127 times in one tick,
                        // StackOverflowException, the server down).
                        if (doorsPassed < 4 && ShutDoorAhead(NextWaypoint() ?? target, target, out door, out dFrom, out dTo)
                            && (notDoor == null || !door.Equals(notDoor)))
                        {
                            doorsPassed++;
                            Progress("a shut door ahead at " + P(door) + ": through it");
                            bot.wppathTraverser.Stop();
                            string fail = null;
                            IEnumerator<object> go = PassDoor(door, dFrom, dTo).GetEnumerator();
                            while (true)
                            {
                                try
                                {
                                    if (!go.MoveNext()) break;
                                }
                                catch (TaskFail f)
                                {
                                    fail = f.Message;
                                    break;
                                }
                                yield return go.Current;
                            }
                            if (fail != null) throw new TaskFail(fail);
                            done = stuck = false;
                            if (!NavigateRoomy(target, WalkSpeed, () => done = true, () => stuck = true, tolerance))
                                throw new TaskFail("no path to " + P(target) + " from " + P(bot.ServerPos.XYZ) + " past the door at " + P(door));
                            straight = false;
                            stallPos = bot.ServerPos.XYZ.Clone();
                            stallCheck = lastGain = BodySeconds;
                            continue;
                        }
                    }
                    // A neighbour coming up with a thing for it: stands for them, then on along a way found anew (Receiving.cs, e8);
                    // the time stood is not the walk's.
                    if (HandoverDue())
                    {
                        double stoodFrom = BodySeconds;
                        foreach (object s in StandForHandover()) yield return s;
                        double stood = BodySeconds - stoodFrom;
                        done = stuck = false;
                        if (!NavigateRoomy(target, WalkSpeed, () => done = true, () => stuck = true, tolerance))
                            throw new TaskFail("no path to " + P(target) + " from " + P(bot.ServerPos.XYZ) + " (stood for a neighbour bringing me something)");
                        straight = false;
                        start += stood;
                        stallPos = bot.ServerPos.XYZ.Clone();
                        stallCheck = lastGain = BodySeconds;
                        continue;
                    }
                    // Not moving for a moment (caught on a corner, a door jamb, a carved block): a step back, a new way.
                    bool stalled = false;
                    if (BodySeconds - stallCheck >= 1.5)
                    {
                        stalled = bot.ServerPos.XYZ.DistanceTo(stallPos) < 0.25;
                        stallPos = bot.ServerPos.XYZ.Clone();
                        stallCheck = BodySeconds;
                    }
                    // Walking straight (no way seen) from under the open sky, now under a roof of ground well below both ends:
                    // down a hole into a cave the line never meant — no further in, as a player walking blind stops when the
                    // land swallows him (12.11 «Проба» e27: Василиса's straight walk to 48723 121 60567 went down a sinkhole and
                    // on through the cave to right under that point, 104, and unstuck found no way out within 12 m).
                    if (straight && skyAtStart && Seconds >= caveCheck)
                    {
                        caveCheck = Seconds + 0.5;
                        BlockPos feetNow = BodyFeet();
                        if (bot.ServerPos.Y < Math.Min(startY, target.Y) - 2.5 && !OpenAbove(feetNow))
                        {
                            bot.wppathTraverser.Stop();
                            throw new TaskFail("walking straight to " + P(target) + " (no way found) took me down under the ground at " + P(feetNow)
                                + ", " + (int)Math.Round(startY - bot.ServerPos.Y) + " below where I set out: not on through the cave — out first (unstuck walks out by its mouth)");
                        }
                    }
                    // Caught at a doorway in winter: a layer of snow ahead under a low lintel (the head does not fit when stepping
                    // up onto it), or under the bot's own feet before one; or a drift (snow blocks) across a passage. Cleared as
                    // a player shovels it, then on.
                    if ((stuck || stalled) && snowCleared < 6)
                    {
                        Vec3d way2 = NextWaypoint() ?? target;
                        double sdx = way2.X - bot.ServerPos.X, sdz = way2.Z - bot.ServerPos.Z, slen = Math.Sqrt(sdx * sdx + sdz * sdz);
                        if (slen > 0.05)
                        {
                            int fy = (int)Math.Floor(bot.ServerPos.Y + 0.01);
                            var ahead = new BlockPos((int)Math.Floor(bot.ServerPos.X + sdx / slen * 0.8), fy, (int)Math.Floor(bot.ServerPos.Z + sdz / slen * 0.8), 0);
                            var here = new BlockPos((int)Math.Floor(bot.ServerPos.X), fy, (int)Math.Floor(bot.ServerPos.Z), 0);
                            bool lowAhead = !Free(ahead.UpCopy(2)) || !Free(here.UpCopy(2));
                            if (!Drifted(ahead) && Drifted(ahead.UpCopy())) ahead = ahead.UpCopy();     // a drift on a step up
                            // A layer of snow on a step up (08.11 «Брод» №69: the cellar's way out, a block up onto a step
                            // with 0.25 of snow on it — 1.25 the legs do not take, the search sees the step as one block):
                            // the step's snow shovelled off, as a player clears it.
                            BlockPos stepUp = ahead.UpCopy();
                            Block onStep = Free(ahead) ? null : sapi.World.BlockAccessor.GetBlock(stepUp, BlockLayersAccess.Solid);
                            bool snowOnStep = onStep != null && onStep.Code != null && onStep.BlockMaterial == EnumBlockMaterial.Snow
                                && onStep.Code.Path.StartsWith("snowlayer", StringComparison.Ordinal);
                            if (lowAhead && (ClearSnowAt(ahead) || ClearSnowAt(here)) || !lowAhead && Drifted(ahead) && ClearSnowAt(ahead)
                                || snowOnStep && ClearSnowAt(stepUp))
                            {
                                snowCleared++;
                                bot.wppathTraverser.Stop();
                                yield return 0.4;
                                done = stuck = false;
                                if (!NavigateRoomy(target, WalkSpeed, () => done = true, () => stuck = true, tolerance))
                                    throw new TaskFail("no path to " + P(target) + " from " + P(bot.ServerPos.XYZ) + " past the snow");
                                stallPos = bot.ServerPos.XYZ.Clone();
                                stallCheck = lastGain = BodySeconds;
                                continue;
                            }
                        }
                    }
                    // Feet in water a block deep (a watering hole in a garden, a ditch) with the way going up out of it: the
                    // pathfinder allows a step of 1.1 and the body steps much less, so it stood at the bottom against the
                    // edge (Аве, 10.10, twenty tries). A player jumps out: so does the bot, before anything else.
                    if ((stuck || stalled) && jumpsOut < 3 && InWater())
                    {
                        Vec3d way = NextWaypoint() ?? target;
                        if (way.Y > bot.ServerPos.Y + 0.4 || bot.CollidedHorizontally)
                        {
                            jumpsOut++;
                            Progress("in the water at " + P(bot.ServerPos.XYZ) + ": jumping out towards " + P(way));
                            foreach (object s in JumpOut(way)) yield return s;
                            done = stuck = false;
                            if (!NavigateRoomy(target, WalkSpeed, () => done = true, () => stuck = true, tolerance))
                                throw new TaskFail("no path to " + P(target) + " from " + P(bot.ServerPos.XYZ) + " out of the water");
                            stallPos = bot.ServerPos.XYZ.Clone();
                            stallCheck = lastGain = BodySeconds;
                            continue;
                        }
                    }
                    // Caught by a door left open (its leaf along the wall): shut, then through it as through any shut door
                    // (the check above finds it ahead and passes it in the middle of the doorway).
                    if ((stuck || stalled) && doorsShut < 1)
                    {
                        BlockPos od = OpenDoorNear();
                        if (od != null)
                        {
                            doorsShut++;
                            bot.wppathTraverser.Stop();
                            Progress("caught by the open door at " + P(od) + ": shutting it, then through it");
                            SetDoor(od, false);
                            yield return 0.4;
                            done = stuck = false;
                            doorCheck = 0;
                            if (!NavigateRoomy(target, WalkSpeed, () => done = true, () => stuck = true, tolerance))
                                throw new TaskFail("no path to " + P(target) + " from " + P(bot.ServerPos.XYZ) + " past the door at " + P(od));
                            straight = false;
                            stallPos = bot.ServerPos.XYZ.Clone();
                            stallCheck = lastGain = BodySeconds;
                            continue;
                        }
                    }
                    // Down in a hole (a road's, in gravel), or buried by the gravel sliding in: out of it, then on.
                    if ((stuck || stalled) && holeTries < 2 && InHole())
                    {
                        holeTries++;
                        var did = new int[2];
                        foreach (object s in ClimbOut(NextWaypoint() ?? target, did)) yield return s;
                        if (did[0] + did[1] > 0)
                        {
                            done = stuck = false;
                            if (!NavigateRoomy(target, WalkSpeed, () => done = true, () => stuck = true, tolerance))
                                throw new TaskFail("no path to " + P(target) + " from " + P(bot.ServerPos.XYZ) + " out of the hole");
                            straight = false;
                            stallPos = bot.ServerPos.XYZ.Clone();
                            stallCheck = lastGain = BodySeconds;
                            continue;
                        }
                    }
                    if ((stuck || stalled) && !straight && retries < 2)
                    {
                        retries++;
                        Progress("caught on the way at " + P(bot.ServerPos.XYZ) + ": a step back and a new way (" + retries + ")");
                        Log("caught at " + P(bot.ServerPos.XYZ) + ": " + (stuck ? "the game's walker gave up" : "")
                            + (stalled ? (stuck ? ", " : "") + "not 0.25 m on in 1.5 s of the body's time" : "")
                            + ", walker " + (bot.wppathTraverser.Active ? "on" : "off") + (TicksLate ? ", ticks late" : ""));
                        foreach (object s in StepBack()) yield return s;
                        done = stuck = false;
                        if (!NavigateRoomy(target, WalkSpeed, () => done = true, () => stuck = true, tolerance))
                            throw new TaskFail("no path to " + P(target) + " from " + P(bot.ServerPos.XYZ) + " (a route of points, goto path=[[x,y,z],...], or someone to lead the way)");
                        stallPos = bot.ServerPos.XYZ.Clone();
                        stallCheck = lastGain = BodySeconds;
                        continue;
                    }
                    if (stuck) throw new TaskFail("stuck on the way to " + P(target) + ", " + N(d) + " m left");
                    if (d < best - 0.5) { best = d; lastGain = BodySeconds; }
                    if (!straight)
                    {
                        left = PathLeft(out pathRef);
                        if (pathRef != bestPath)
                        {
                            // A new way (round a door, out of a hole, after a step back): measured from here on, and the
                            // time it may take grows with it.
                            bestPath = pathRef;
                            bestLeft = left;
                            if (autoTimeout && left > 0) timeout = Math.Max(timeout, BodySeconds - start + 15 + left * 1.5);
                        }
                        else if (left >= 0 && left < bestLeft - 0.5)
                        {
                            bestLeft = left;
                            lastGain = BodySeconds;
                        }
                    }
                    if (BodySeconds - lastGain > 8) throw new TaskFail("cannot get closer to " + P(target) + ", " + N(d) + " m left");
                    if (BodySeconds - start > timeout) throw new WalkTimedOut("walking to " + P(target) + " took too long, " + N(d) + " m left");
                    yield return null;
                }
            }
            finally
            {
                if (bot != null)
                {
                    bot.wppathTraverser.Stop();
                    bot.linepathTraverser.Stop();
                }
                StopWalkAnim();
            }
        }

        /// <summary>
        /// Whether walking straight from a to b can work: along the line, at every half block, room for the body
        /// (feet and head free), a step of one block up or a drop of up to three down, as a walker manages. Water counts
        /// as free (one swims). Used where the pathfinder found nothing, so a blind walk does not go into walls.
        /// A layer of snow (a carpet, a bottom slab) is where one stands, as in FeetCell: taken for a block to step up on,
        /// it lifted the check a whole block and everything a block high under it went unseen (Аве, 14.10 22:43: no way
        /// into the barn yard, its gate shutting in two mouflons, — «walking straight» from the meadow into the stone
        /// fence of the garden, «caught» there again and again).
        /// </summary>
        bool StraightWalkable(Vec3d a, Vec3d b)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            double dx = b.X - a.X, dz = b.Z - a.Z, len = Math.Sqrt(dx * dx + dz * dz);
            if (len < 0.5) return true;
            int steps = (int)Math.Ceiling(len / 0.5);
            int h = FeetCell(a).Y, px = FeetCell(a).X, pz = FeetCell(a).Z;      // px, pz: the column it steps from
            var c = new BlockPos(0, 0, 0, 0);
            for (int i = 1; i <= steps; i++)
            {
                double f = (double)i / steps;
                c.Set((int)Math.Floor(a.X + dx * f), h, (int)Math.Floor(a.Z + dz * f));
                // Not straight through a fire or down a burning kiln's pit, nor brushing one with the body's width (07.11
                // «Брод» №40: «walking straight» into it; a kiln's fire reaches 0.125 into the next cell)
                double px0 = a.X + dx * f, pz0 = a.Z + dz * f;
                for (int ox = (int)Math.Floor(px0 - 0.45); ox <= (int)Math.Floor(px0 + 0.45); ox++)
                    for (int oz = (int)Math.Floor(pz0 - 0.45); oz <= (int)Math.Floor(pz0 + 0.45); oz++)
                        for (int fy = -3; fy <= 1; fy++)
                            if (FireAt(ba, ox, h + fy, oz)) return false;
                // Not through the corner between two blocks: across a diagonal, one of the two cells beside it has to let the
                // body (0.6 wide) by — room in it, or a step of a block up onto it. 11.11 «Проба»: Марфа in a ruin's nook
                // (48344 105 60850), the way out a diagonal between a ground pile and a cobblestone corner, «stuck on the way»
                // some twenty times.
                if (c.X != px && c.Z != pz && !PassBeside(new BlockPos(px, h, c.Z, 0)) && !PassBeside(new BlockPos(c.X, h, pz, 0))) return false;
                if (RoomToStand(c))
                {
                    // Down to the ground below, at most three blocks: into a layer of snow on it, not onto it.
                    int fall = 0;
                    while (fall < 4 && Free(c) && LowFloorTop(c.DownCopy()) >= 0 && ba.GetBlock(c.DownCopy(), BlockLayersAccess.Fluid).Id == 0)
                    {
                        c.Y--;
                        fall++;
                    }
                    if (fall > 3) return false;
                    h = c.Y;
                    px = c.X;
                    pz = c.Z;
                    continue;
                }
                // One block up, if there is room for the body above it: onto a block or a step, not over a fence or a
                // wall (taller than a block, whatever is above it). And room to rise where it steps from: under a ceiling
                // two blocks high the head meets the rock (e289, StepUnderCeiling).
                if (TopOf(c) > 1.01 || !Free(new BlockPos(px, h + 2, pz, 0))) return false;
                c.Y++;
                if (RoomToStand(c))
                {
                    h = c.Y;
                    px = c.X;
                    pz = c.Z;
                    continue;
                }
                return false;
            }
            return true;
        }

        /// <summary>A cell beside a diagonal step the body brushes past: room to stand in it, or a block (no taller than one) with room over it.</summary>
        bool PassBeside(BlockPos c) => RoomToStand(c) || TopOf(c) <= 1.01 && RoomToStand(c.UpCopy());

        /// <summary>A cell the body stands in: empty or with only something low in it (snow), and room for 1.85 above that.</summary>
        bool RoomToStand(BlockPos c)
        {
            double low = LowFloorTop(c);
            return low >= 0 && Free(c.UpCopy()) && (low + 1.85 <= 2.0 || Free(c.UpCopy(2)));
        }

        // Clients animate walking, swimming and climbing themselves from the synced controls.
        void StartWalkAnim() { }

        void StopWalkAnim() { }
    }
}
