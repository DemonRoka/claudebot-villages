using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Why a bot swings at a block. The check depends on the reason. Inspired by Vintage Bot Story (Metalismatic).
    /// </summary>
    public enum BreakWhy
    {
        /// <summary>A job on the world someone gave it or its routine took: mining, a vein, a probe pit, soil, a road, a
        /// garden, a cellar, felling. Natural ground and what grows; what was built — only in its own village's building or a
        /// ruin.</summary>
        Work,

        /// <summary>For its own passage: steps cut up or down, digging itself out, a staircase down, blocks for a pillar. No
        /// one asked for it, so nothing built, no door or chest, nothing in someone's building or a player's yard.</summary>
        Way,

        /// <summary>Taking up what this bot set itself or its job names and vouches for with its own checks (its steps taken
        /// back, its pit's cover, its charcoal pile, an anvil moved, an empty store carried elsewhere): only another bot's steps
        /// and a land claim stop it.</summary>
        Own
    }

    /// <summary>
    /// THE ONE ANSWER TO «MAY I BREAK THIS?» for every block a bot digs (DigBlock in Mining.cs asks it before the walk there
    /// and again before the last hit; felling and leaf stripping ask it too). 11.11: bots must behave like players
    /// and not wreck players' builds; the checks were scattered (DigRefusal for plans, CutOk for steps, WorkBlocked here and
    /// there) and most callers of DigBlock asked none of them.
    ///
    /// Inspired by Vintage Bot Story (Metalismatic). Each hit needs a reason and checks who placed the block (steps.json),
    /// land claims, players' yards (beds in village.json), the server's grid recipes and the game's terrain categories. It also checks the
    /// building boxes (Buildings.cs) — a building of the bot's own village may be taken down, anyone else's not; the game's
    /// ruins (Infra.cs InAncientRuin) are nobody's.
    ///
    /// A refusal is a sentence beginning «refused to break …» (FailReason reads it as "blocked"), put in outcome[0] of the
    /// dig and said in the job's progress, so the routine and the agent see why the block stays.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>How far round a player's bed is his yard: to get through a bot breaks nothing there.</summary>
        const int YardR = 6;

        enum BreakNature { Natural, Thing, Built }

        /// <summary>
        /// Null when the bot may break the block at p for this reason; else «refused to break &lt;code&gt; at x y z: why».
        /// forPlayer: the player it works for (null: the job's for=, then whom it talked to, its village's players).
        /// </summary>
        internal string BreakRefusal(BlockPos p, BreakWhy why, string forPlayer = null)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(p);
            if (b == null || b.Id == 0 || b.Code == null) return null;
            string at = b.Code.ToShortString() + " at " + P(p);

            // 1. Steps a bot put (steps.json). Its own it takes back, cuts through and climbs as it likes (a kept one — a way
            // left for everyone — not for work); another bot's step is its way back: only that bot's taking back removes it.
            StepBlock step = StepAt(p);
            bool leftStep = false;          // another bot's step that gives way to this one: a step, as its own are (no «built»)
            if (step != null)
            {
                bool mine = def != null && step.Bot == def.Id;
                if (why == BreakWhy.Own && mine) return null;
                // Left in a door's doorstep it shuts the door: dug to get through, or taken up going down it to the door, as a
                // player clears his doorway (16.11 «Проба» e152: Василиса's two blocks of soil in front of the cellar's door
                // shut Ярополк in for 20 minutes).
                if (!mine && !step.Keep && why != BreakWhy.Work && DoorOfDoorstep(p) != null) return null;
                // Left in a cellar's lid cell it keeps the lid from being laid (20.11 «Проба» Зарево: Ульяна's escape pillar
                // went up in the lid's column, 47834 109 61009 «taken by soil-low-none», «a step bot №12 put»): anyone's.
                if (!mine && !step.Keep && CellarLid(p) != null) return null;
                if (!mine)
                {
                    // Its way back while it is by it; left behind, or in this bot's own body, it is ground like any other (24.11
                    // «Тест-100» e11: in the hollow by Дубрава's middle Анфиса's and Демьян's steps walled Боян in — his stair
                    // out was planned through them and refused, and Демьян's pillar went up in the cell Боян stood in).
                    if (!OthersStepYields(step, p, why))
                        return Refused(at, "a step bot №" + step.Bot + " put to climb by — only its own taking back (steps clean) removes it");
                    leftStep = true;        // (on: a claim, a smouldering pit, a cellar's shell still refuse it)
                }
                else
                {
                    if (step.Keep && why == BreakWhy.Work) return Refused(at, "my kept step, left as a way for everyone — I don't dig it for work");
                    return null;
                }
            }

            // 2. A land claim, reinforcement: the game would refuse a player there, so the bot refuses itself — for its own
            // things too (an anvil moved, a pit opened: set up where it may work, or asked by one who may).
            string claim = ClaimRefusal(p, forPlayer);
            if (claim != null) return Refused(at, claim);

            // 2a. A smouldering charcoal pit: its lid, its wood and the cover on them stay shut till it burns out — for anyone,
            // its own builder too (14.11 «Проба» валундрагм: Ярополк's pit smouldered, Василиса dug the cover over the other
            // pile for a lid of her own, and the wood burnt away with no charcoal).
            BlockPos lid = LitPitBy(ba, p);
            if (lid != null)
                return Refused(at, "a charcoal pit smoulders here (its lid at " + P(lid) + ") — opened, the air gets in and the wood "
                    + "burns away with no charcoal; it stays shut till it burns out");
            // 2b. A finished cellar's shell — its walls, floor and roof, and the ground over the roof: opened only by its lid
            // (20.11 «Проба» Зарево, the admin's photo: the roof dug open over several cells; the mod's unstuck dug «a stair
            // out» or «up the shaft» through the roof's soil six times in four days, soil being natural ground to the guard).
            string shell = CellarShell(p);
            if (shell != null) return Refused(at, shell);
            if (why == BreakWhy.Own || leftStep) return null;

            // 3. What it holds: a chest, a vessel, a pile would spill its things on the ground. (A bucket, a pot, a bowl
            // goes up whole with what is in it — BlockContainer.OnBlockBroken keeps the contents.)
            BlockEntity be = ba.GetBlockEntity(p);
            if (be is BlockEntityContainer box && !(b is BlockContainer))
            {
                int held = 0;
                foreach (ItemSlot slot in box.Inventory) if (!slot.Empty) held++;
                if (held > 0) return Refused(at, (ShutAway(be) ? "it is not empty" : "it holds " + held + " stack(s)") + " — the game would spill them on the ground; empty it first");
            }

            // 4. Litter: tall grass, flowers, a layer of snow — anything a placed block replaces; a player sweeps it unthinking.
            if (b.Replaceable >= 6000) return null;

            string built;
            BreakNature nature = NatureOf(p, b, be, out built);
            string bName = null, bOwner = null, bVillage = null, bKind = null;
            BuildingBoxes boxes = BuildingBoxes.Of(sapi);
            bool inBox = boxes != null && boxes.At(p.X, p.Y, p.Z, out bName, out bOwner, out bVillage, out bKind);
            bool ownBox = inBox && OwnVillageBox(bVillage);
            string building = inBox ? BuildingSaid(bName, bOwner, bVillage, bKind) : null;

            if (why == BreakWhy.Way)
            {
                if (be != null && b.EntityClass != "Transient")
                    return Refused(at, "a door, a chest, a station or a sign is opened or gone round to get through — never broken");
                if (nature == BreakNature.Built && !InAncientRuin(p.X, p.Y, p.Z))
                    return Refused(at, built + " — someone built this; I don't break it to get through");
                if (nature == BreakNature.Thing) return Refused(at, "someone set this here; I don't break it to get through");
                if (inBox && !ownBox) return Refused(at, "it is part of " + building + " — to get through I break nothing in someone's building");
                string yard = PlayerYard(p);
                if (yard != null) return Refused(at, yard + " — to get through I break nothing in a player's yard");
                return null;
            }

            // Work.
            if (nature == BreakNature.Built)
            {
                if (ownBox) return null;                                   // its own village's building: built, rebuilt, taken down
                if (InOwnLogStack(p, b)) return null;                      // its village's log stack: the logs laid there are its stock
                if (InOwnFiringPlace(p, b)) return null;                   // packed dirt of its village's firing place or plot (14.11 Забава)
                if (InAncientRuin(p.X, p.Y, p.Z)) return null;             // the world's ruin: nobody's (14.10 road 607)
                return Refused(at, built + (inBox ? "; it is part of " + building : "")
                    + " — someone built this, I don't break it (for work I take down only a building of my own village, a ruin or my own steps)");
            }
            if (nature == BreakNature.Thing && be is BlockEntityContainer && inBox && !ownBox)
                return Refused(at, "it is a store in " + building + " — not mine to take up");
            if (nature == BreakNature.Natural && inBox && !ownBox && BuiltNear(p, 1))
                return Refused(at, "it is in " + building + ", right by what was built there — not mine to dig");
            return null;
        }

        /// <summary>How near its owner a step is still its way (it stands by it, climbs it, is down the hole it leads out of).</summary>
        const double StepOwnerNear = 8;

        /// <summary>
        /// Whether another bot's step at p gives way to this bot: it is in this bot's own body (stuck in it, the head's or the
        /// feet's cell — any reason: a player digs out what he is stuck in), or, to get through (Way), it is not a step kept for
        /// everyone and its owner is not by it (StepOwnerNear) — left behind it is soft ground, as a player sees it.
        /// </summary>
        bool OthersStepYields(StepBlock step, BlockPos p, BreakWhy why)
        {
            if (InOwnBody(p)) return true;
            if (why != BreakWhy.Way || step.Keep) return false;
            var mid = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
            if (mgr != null)
                foreach (ClaudeBotSystem b in mgr.Bots)
                    if (b.def != null && b.def.Id == step.Bot && b.InWorld && b.bot.ServerPos.DistanceTo(mid) <= StepOwnerNear) return false;
            return true;
        }

        /// <summary>Another bot's step at p that is not this bot's to cut on its way (OthersStepYields): planners go round it,
        /// so a stair or a cut is never planned through what the guard then refuses.</summary>
        bool StepBarsMe(BlockPos p)
        {
            StepBlock s = StepAt(p);
            return s != null && (def == null || s.Bot != def.Id) && !OthersStepYields(s, p, BreakWhy.Way);
        }

        /// <summary>The cell is one the body is in: its feet's or head's, or its box reaches into it.</summary>
        bool InOwnBody(BlockPos p)
        {
            if (bot == null) return false;
            BlockPos f = BodyFeet();
            if (p.X == f.X && p.Z == f.Z && (p.Y == f.Y || p.Y == f.Y + 1)) return true;
            return BoxInBlockCell(bot, p);
        }

        /// <summary>The entity's collision box reaches into the cell (a hair's breadth not counted).</summary>
        static bool BoxInBlockCell(Entity e, BlockPos p)
        {
            if (e?.CollisionBox == null) return false;
            const double eps = 0.02;
            double x = e.ServerPos.X, y = e.ServerPos.Y, z = e.ServerPos.Z;
            var c = e.CollisionBox;
            return x + c.X2 > p.X + eps && x + c.X1 < p.X + 1 - eps
                && y + c.Y2 > p.Y + eps && y + c.Y1 < p.Y + 1 - eps
                && z + c.Z2 > p.Z + eps && z + c.Z1 < p.Z + 1 - eps;
        }

        /// <summary>
        /// Someone else's body (a bot, a player, a beast — not a thing lying there) in the cell: no block goes there, as the
        /// game refuses a player's block where an entity stands (24.11 «Тест-100» e11: Демьян's pillar went up in the cell
        /// Боян stood in, and Боян was shut inside it). Null when the cell is clear.
        /// </summary>
        Entity SomeoneInCell(BlockPos p)
        {
            var mid = new Vec3d(p.X + 0.5, p.Y + 0.5, p.Z + 0.5);
            foreach (Entity e in sapi.World.GetEntitiesAround(mid, 2f, 3f, x => x != null && x.Alive && x != bot && !(x is EntityItem) && x.CollisionBox != null))
                if (BoxInBlockCell(e, p)) return e;
            return null;
        }

        /// <summary>The refusal as the dig says it; logged once a minute a block.</summary>
        /// <summary>
        /// The lid of a smouldering charcoal pit that p shuts or is part of: p is the lid, a pile of its wood, or touches
        /// either face to face (the cover, the floor, the walls — what the game's pit checks for holes). Null otherwise.
        /// </summary>
        static BlockPos LitPitBy(IBlockAccessor ba, BlockPos p)
        {
            var start = new List<BlockPos> { p };
            foreach (BlockFacing f in BlockFacing.ALLFACES) start.Add(p.AddCopy(f));
            foreach (BlockPos c in start)
            {
                if (ba.GetBlockEntity(c) is BlockEntityCharcoalPit) return c;
                if (!IsFirewoodPile(ba, c)) continue;
                // the wood under a lid: every pile joined to this one, face to face, looked at for a lit lid beside it
                var seen = new HashSet<long> { Key(c) };
                var queue = new Queue<BlockPos>();
                queue.Enqueue(c);
                while (queue.Count > 0 && seen.Count <= 300)
                {
                    BlockPos q = queue.Dequeue();
                    foreach (BlockFacing f in BlockFacing.ALLFACES)
                    {
                        BlockPos n = q.AddCopy(f);
                        if (seen.Contains(Key(n)) || ba.GetChunkAtBlockPos(n) == null) continue;
                        seen.Add(Key(n));
                        if (ba.GetBlockEntity(n) is BlockEntityCharcoalPit) return n;
                        if (IsFirewoodPile(ba, n)) queue.Enqueue(n);
                    }
                }
            }
            return null;
        }

        string Refused(string at, string why)
        {
            string s = "refused to break " + at + ": " + why;
            double now = Seconds;
            double last;
            if (!breakRefusedSaid.TryGetValue(at, out last) || now - last > 60)
            {
                breakRefusedSaid[at] = now;
                if (breakRefusedSaid.Count > 200) breakRefusedSaid.Clear();
                Log(s);
            }
            return s;
        }

        readonly Dictionary<string, double> breakRefusedSaid = new Dictionary<string, double>();
        string breakRefusalShown;
        double breakRefusalShownAt;

        /// <summary>A dig's refusal in the job's progress line (the panel, state.json, the routine's look at the job), once a
        /// minute the same; the dig's own result carries it to the job's end message.</summary>
        void BreakRefusedSay(string s)
        {
            if (job == null || (s == breakRefusalShown && Seconds - breakRefusalShownAt < 60)) return;
            breakRefusalShown = s;
            breakRefusalShownAt = Seconds;
            Progress(s);
        }

        /// <summary>
        /// Natural (the world made it or it grows), a thing (a player takes it up with a hit, as a whole: a bucket, a pot, a
        /// mould, an empty basket, a pile of charcoal, a skep), or built (walls, floors, doors, beds, stations); built: why so.
        /// </summary>
        BreakNature NatureOf(BlockPos p, Block b, BlockEntity be, out string built)
        {
            built = null;
            // A tree's own wood and leaves (placed logs have no felling group).
            if (b.Attributes != null && b.Attributes["treeFellingGroupCode"].AsString(null) != null) return BreakNature.Natural;
            if (b is BlockMicroBlock) { built = "it is chiseled"; return BreakNature.Built; }
            if (b is BlockBaseDoor) { built = "it is a door"; return BreakNature.Built; }
            if (b is BlockBed) { built = "it is a bed"; return BreakNature.Built; }
            if (b is BlockContainer || b is BlockLayeredSlowDig || b is BlockCharcoalPile || b is BlockSkep
                || b.Code.Path.StartsWith("wildbeehive") || be is BlockEntityContainer)
                return BreakNature.Thing;
            if (be is BlockEntityToolMold tm) { if (tm.FillLevel <= 0) return BreakNature.Thing; built = "metal is in the mould"; return BreakNature.Built; }
            if (be is BlockEntityIngotMold im) { if (im.FillLevelLeft <= 0 && im.FillLevelRight <= 0) return BreakNature.Thing; built = "metal is in the mould"; return BreakNature.Built; }
            EnumBlockMaterial m = b.BlockMaterial;
            switch (m)
            {
                case EnumBlockMaterial.Plant:
                case EnumBlockMaterial.Leaves:
                case EnumBlockMaterial.Snow:
                case EnumBlockMaterial.Ice:
                case EnumBlockMaterial.Water:
                case EnumBlockMaterial.Lava:
                case EnumBlockMaterial.Air:
                case EnumBlockMaterial.Fire:
                case EnumBlockMaterial.Mantle:
                case EnumBlockMaterial.Ore:
                    return BreakNature.Natural;
            }
            bool recipe = MadeByRecipe(b);
            if (m == EnumBlockMaterial.Soil || m == EnumBlockMaterial.Gravel || m == EnumBlockMaterial.Sand || m == EnumBlockMaterial.Stone)
            {
                if (!recipe) return BreakNature.Natural;
                // Packed dirt, terra preta: hands make them, and yet they lie in the world by themselves — built only with
                // something built beside (по мотивам Vintage Bot Story: «рецепт только подносит блок к вопросу мира»).
                // Cobblestone, drystone, stone bricks (Stone with a recipe) are walls whatever stands by.
                if (m != EnumBlockMaterial.Stone && TerrainTab(b) && !BuiltNear(p, 2)) return BreakNature.Natural;
                built = "hands make it (the server has a grid recipe for it)" + (m != EnumBlockMaterial.Stone ? " and something built stands by it" : "");
                return BreakNature.Built;
            }
            if (!recipe && be == null && TerrainTab(b)) return BreakNature.Natural;      // the game's own terrain (a mod's rock)
            built = recipe ? "hands make it (the server has a grid recipe for it)"
                : "it is " + m.ToString().ToLowerInvariant() + " — the world does not make such by itself";
            return BreakNature.Built;
        }

        static bool TerrainTab(Block b)
        {
            if (b.CreativeInventoryTabs == null) return false;
            foreach (string t in b.CreativeInventoryTabs) if (t == "terrain") return true;
            return false;
        }

        static HashSet<int> recipeBlocks;

        /// <summary>
        /// The game says hands make it: a grid recipe on the server has this block for its output (по мотивам Vintage Bot
        /// Story: Crafting.RecipesFor — the server's registry, not a list of codes). Read once (the recipes are loaded with
        /// the world and do not change).
        /// </summary>
        bool MadeByRecipe(Block b)
        {
            if (recipeBlocks == null)
            {
                var set = new HashSet<int>();
                var all = GridRecipesProp == null ? null : GridRecipesProp.GetValue(sapi.World) as System.Collections.IEnumerable;
                if (all == null) return false;                   // not loaded yet: the other facts decide, asked again later
                foreach (object o in all)
                {
                    var r = o as GridRecipe;
                    Block made = r?.Output?.ResolvedItemStack?.Block;
                    if (made != null) set.Add(made.Id);
                }
                if (set.Count == 0) return false;
                recipeBlocks = set;
            }
            return recipeBlocks.Contains(b.Id);
        }

        /// <summary>A land claim the bot may not break in, or reinforcement; null when neither.</summary>
        string ClaimRefusal(BlockPos p, string forPlayer)
        {
            LandClaim[] claims = sapi.World.Claims.Get(p);
            if (claims != null && claims.Length > 0)
            {
                var names = new List<string>();
                foreach (string n in new[] { forPlayer, job?.Args?["for"]?.ToString(), talkPartner })
                    if (!string.IsNullOrEmpty(n) && !names.Contains(n)) names.Add(n);
                foreach (string n in VillagePlayers()) if (!names.Contains(n)) names.Add(n);
                bool granted = false;
                foreach (string n in names)
                {
                    IPlayer pl = PlayerByName(n);
                    if (pl != null)
                    {
                        if (sapi.World.Claims.TestAccess(pl, p, EnumBlockAccessFlags.BuildOrBreak) == EnumWorldAccessResponse.Granted) { granted = true; break; }
                        continue;
                    }
                    // Offline: the claim is that player's own.
                    bool own = true;
                    foreach (LandClaim c in claims) if (!string.Equals(c.LastKnownOwnerName, n, StringComparison.OrdinalIgnoreCase)) own = false;
                    if (own) { granted = true; break; }
                }
                if (!granted)
                    return "it is in " + claims[0].LastKnownOwnerName + "'s land claim"
                        + (names.Count > 0 ? ", and none I work for (" + string.Join(", ", names.ToArray()) + ") may break there" : " (say for whom I work: for=PlayerName)");
            }
            ModSystemBlockReinforcement rein = sapi.ModLoader.GetModSystem<ModSystemBlockReinforcement>();
            if (rein != null && rein.IsReinforced(p)) return "it is reinforced";
            return null;
        }

        // ---- the village board (village.json), read again when it changes ----

        static DateTime guardBoardSeen = DateTime.MinValue;
        static readonly Dictionary<int, string> guardVillageNames = new Dictionary<int, string>();
        static readonly Dictionary<string, int> guardPlayerVillages = new Dictionary<string, int>();
        static readonly List<string> guardBedOwners = new List<string>();
        static readonly List<int[]> guardBeds = new List<int[]>();
        /// <summary>The villages' log stacks by their stores (done «logstack», «logstack-2»… — woodstack.py): village id,
        /// x0, y0, z0, w, d, h.</summary>
        static readonly List<int[]> guardLogStacks = new List<int[]>();

        /// <summary>
        /// A placed log in a log stack of the bot's own village (village.json done «logstack*»: the corner, W×D×H). 11.11
        /// «Проба» Ярополк: he laid 16 logs in the stack by the store and the routine's «взять брёвна из штабеля» was
        /// refused three times — «it is wood — the world does not make such by itself — someone built this».
        /// </summary>
        bool InOwnLogStack(BlockPos p, Block b)
        {
            if (def == null || b?.Code == null || !b.Code.Path.StartsWith("log-placed-")) return false;
            GuardBoard();
            int v = VillageOf(def.Id);
            if (v == 0) return false;
            foreach (int[] s in guardLogStacks)
                if (s[0] == v && p.X >= s[1] && p.X < s[1] + s[4] && p.Y >= s[2] && p.Y < s[2] + s[6]
                    && p.Z >= s[3] && p.Z < s[3] + s[5]) return true;
            return false;
        }

        /// <summary>
        /// Hand-packed dirt (a floor, a path) inside the bot's own village's firing place (village.json done «kilnyard*»: the
        /// north-west corner on the floor level, W×D) or on one of its plots (plots[].area x1 z1 x2 z2): the village's own
        /// ground, where a pit is dug. 14.11 «Проба» Забава (Зарево): the pit at 47822 110 61013 inside her own firing place was
        /// «refused to break packeddirt … someone built this» — hands make packed dirt and the yard's floor was trodden flat.
        /// Only packed dirt, only own village; the guard stays for every other place and block.
        /// </summary>
        bool InOwnFiringPlace(BlockPos p, Block b)
        {
            if (def == null || b?.Code == null || !b.Code.Path.StartsWith("packeddirt")) return false;
            GuardBoard();
            int v = VillageOf(def.Id);
            if (v == 0) return false;
            foreach (int[] s in guardYards)
                if (s[0] == v && p.X >= s[1] && p.X <= s[3] && p.Z >= s[2] && p.Z <= s[4]
                    && (s[5] == int.MinValue || (p.Y >= s[5] - 3 && p.Y <= s[5] + 1))) return true;
            return false;
        }

        /// <summary>The villages' firing places and plots: village id, x1, z1, x2, z2, floor y (int.MinValue: any height).</summary>
        static readonly List<int[]> guardYards = new List<int[]>();

        /// <summary>The finished cellars (done «cellar», state vessels or sealed): the room x1, y1, z1, x2, y2, z2 (its corners,
        /// two high); their names; the lids' cells «x,y,z» → the cellar's index.</summary>
        static readonly List<int[]> guardCellars = new List<int[]>();
        static readonly List<string> guardCellarNames = new List<string>();
        static readonly Dictionary<string, int> guardLids = new Dictionary<string, int>();

        static void GuardCellar(int village, string name, JObject cel)
        {
            string state = (string)cel["state"];
            if ((state != "vessels" && state != "sealed") || !(cel["inside"] is JArray inside) || inside.Count == 0) return;
            int x1 = int.MaxValue, y1 = int.MaxValue, z1 = int.MaxValue, x2 = int.MinValue, z2 = int.MinValue;
            foreach (JToken t in inside)
            {
                if (!(t is JArray c) || c.Count < 3) continue;
                x1 = Math.Min(x1, (int)c[0]); x2 = Math.Max(x2, (int)c[0]);
                y1 = Math.Min(y1, (int)c[1]);
                z1 = Math.Min(z1, (int)c[2]); z2 = Math.Max(z2, (int)c[2]);
            }
            if (x1 == int.MaxValue) return;
            int idx = guardCellars.Count;
            guardCellars.Add(new[] { x1, y1, z1, x2, y1 + 1, z2 });
            guardCellarNames.Add("the cellar of " + (name.Length > 0 ? name : "village " + village));
            foreach (string key in new[] { "seal", "oldSeal" })
                foreach (JToken t in cel[key] as JArray ?? new JArray())
                    if (t is JArray s && s.Count >= 3 && key == "seal") guardLids[(int)s[0] + "," + (int)s[1] + "," + (int)s[2]] = idx;
            // (a door hung in the doorway: its two cells are the way in, a door is opened, never broken — the door rule)
            if (cel["door"] is JArray d && d.Count >= 3 && !(d[0] is JArray))
                for (int dy = 0; dy < 2; dy++) guardLids[(int)d[0] + "," + ((int)d[1] + dy) + "," + (int)d[2]] = idx;
        }

        /// <summary>The finished cellar whose lid (or doorway) cell p is, by name; null when none.</summary>
        string CellarLid(BlockPos p)
        {
            GuardBoard();
            int i;
            return guardLids.TryGetValue(p.X + "," + p.Y + "," + p.Z, out i) ? guardCellarNames[i] : null;
        }

        /// <summary>
        /// Why p may not be broken as part of a finished cellar's shell — a wall, the floor, the roof or the two layers of
        /// ground over it, a cell round the room — or null: its lid's cells and the room's own air are open to anyone.
        /// </summary>
        string CellarShell(BlockPos p)
        {
            GuardBoard();
            for (int i = 0; i < guardCellars.Count; i++)
            {
                int[] r = guardCellars[i];
                if (p.X < r[0] - 1 || p.X > r[3] + 1 || p.Z < r[2] - 1 || p.Z > r[5] + 1 || p.Y < r[1] - 1 || p.Y > r[4] + 2) continue;
                bool room = p.X >= r[0] && p.X <= r[3] && p.Z >= r[2] && p.Z <= r[5] && p.Y >= r[1] && p.Y <= r[4];
                if (room || guardLids.ContainsKey(p.X + "," + p.Y + "," + p.Z)) return null;
                string part = p.Y < r[1] ? "its floor" : p.Y > r[4] ? "its roof" : "its wall";
                return "it is " + part + " — " + guardCellarNames[i] + " is opened only by its lid (cellar open), its shell never "
                    + "dug: out of it — unstuck, by the lid";
            }
            return null;
        }

        static void GuardBoard()
        {
            string path = Path.Combine(GamePaths.DataPath, "claudebots", "village.json");
            DateTime stamp;
            try { stamp = File.Exists(path) ? File.GetLastWriteTimeUtc(path) : DateTime.MinValue; }
            catch (Exception) { return; }
            if (stamp == guardBoardSeen) return;
            guardBoardSeen = stamp;
            guardVillageNames.Clear(); guardPlayerVillages.Clear(); guardBedOwners.Clear(); guardBeds.Clear(); guardLogStacks.Clear(); guardYards.Clear();
            guardCellars.Clear(); guardCellarNames.Clear(); guardLids.Clear();
            if (stamp == DateTime.MinValue) return;
            try
            {
                JObject board = JObject.Parse(File.ReadAllText(path));
                foreach (JToken t in board["villages"] as JArray ?? new JArray())
                    if (t is JObject v && v["id"] != null)
                    {
                        guardVillageNames[(int)v["id"]] = (string)v["name"] ?? "";
                        if (v["plots"] is JArray plots)
                            foreach (JToken pt in plots)
                                try
                                {
                                    if (pt is JObject plot && plot["area"] is JArray ar && ar.Count >= 4)
                                        guardYards.Add(new[] { (int)v["id"], Math.Min((int)ar[0], (int)ar[2]), Math.Min((int)ar[1], (int)ar[3]),
                                            Math.Max((int)ar[0], (int)ar[2]), Math.Max((int)ar[1], (int)ar[3]), int.MinValue });
                                }
                                catch (Exception) { }
                        if (v["done"] is JObject cdone && cdone["cellar"] is JObject cel)
                            try { GuardCellar((int)v["id"], (string)v["name"] ?? "", cel); }
                            catch (Exception) { }
                        if (v["done"] is JObject done)
                            foreach (var kv in done)
                            {
                                if (kv.Key == "kilnyard" || kv.Key.StartsWith("kilnyard-"))
                                {
                                    try
                                    {
                                        if (kv.Value is JObject ky && ky["at"] is JArray ka && ka.Count >= 3)
                                        {
                                            int kx = (int)ka[0], kz = (int)ka[2];
                                            guardYards.Add(new[] { (int)v["id"], kx, kz, kx + ((int?)ky["w"] ?? 11) - 1, kz + ((int?)ky["d"] ?? 11) - 1, (int)ka[1] });
                                        }
                                    }
                                    catch (Exception) { }
                                    continue;
                                }
                                if (kv.Key != "logstack" && !kv.Key.StartsWith("logstack-")) continue;
                                if (!(kv.Value is JObject s) || !(s["at"] is JArray at) || at.Count < 3) continue;
                                try
                                {
                                    guardLogStacks.Add(new[] { (int)v["id"], (int)at[0], (int)at[1], (int)at[2],
                                        (int?)s["w"] ?? 4, (int?)s["d"] ?? 3, (int?)s["h"] ?? 3 });
                                }
                                catch (Exception) { }
                            }
                    }
                if (board["members"] is JObject members)
                    foreach (var kv in members)
                        if (kv.Key.StartsWith("p:") && (kv.Value as JObject)?["village"] != null)
                            guardPlayerVillages[kv.Key.Substring(2)] = (int)kv.Value["village"];
                foreach (JToken t in board["playerBeds"] as JArray ?? new JArray())
                    if (t is JObject bed && bed["pos"] is JArray a && a.Count >= 3)
                    {
                        guardBeds.Add(new[] { (int)a[0], (int)a[1], (int)a[2] });
                        guardBedOwners.Add((string)bed["who"] ?? "a player");
                    }
            }
            catch (Exception) { }
        }

        /// <summary>Players of the bot's village (its elder and members); of a bot of the base — the players whose beds are there.</summary>
        List<string> VillagePlayers()
        {
            GuardBoard();
            var list = new List<string>();
            int v = def == null ? 0 : VillageOf(def.Id);
            foreach (var kv in guardPlayerVillages) if (kv.Value == v && v != 0) list.Add(kv.Key);
            if (v == 0) foreach (string who in guardBedOwners) if (!list.Contains(who)) list.Add(who);
            return list;
        }

        /// <summary>A building box of the bot's own village (not the base: the base is the player's).</summary>
        bool OwnVillageBox(string village)
        {
            if (string.IsNullOrEmpty(village) || village == "base" || def == null) return false;
            GuardBoard();
            int v = VillageOf(def.Id);
            if (v == 0) return false;
            string name;
            if (village == v.ToString()) return true;
            return guardVillageNames.TryGetValue(v, out name) && string.Equals(name, village, StringComparison.OrdinalIgnoreCase);
        }

        static string BuildingSaid(string name, string owner, string village, string kind)
        {
            string what = !string.IsNullOrEmpty(name) ? "«" + name + "»" : "a building" + (!string.IsNullOrEmpty(kind) ? " (" + kind + ")" : "");
            if (village == "base") return what + " of the player's base";
            return what + (!string.IsNullOrEmpty(village) ? " of " + village : "") + (!string.IsNullOrEmpty(owner) ? " (owner " + owner + ")" : "");
        }

        /// <summary>«PlayerA's bed at x y z is 4 blocks off» when p is within YardR of a player's bed; else null.</summary>
        string PlayerYard(BlockPos p)
        {
            GuardBoard();
            for (int i = 0; i < guardBeds.Count; i++)
            {
                int[] c = guardBeds[i];
                int d = Math.Max(Math.Abs(c[0] - p.X), Math.Max(Math.Abs(c[1] - p.Y), Math.Abs(c[2] - p.Z)));
                if (d <= YardR) return guardBedOwners[i] + "'s bed at " + c[0] + " " + c[1] + " " + c[2] + " is " + d + " blocks off";
            }
            return null;
        }
    }
}
