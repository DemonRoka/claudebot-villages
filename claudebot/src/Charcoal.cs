using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// A charcoal pit as the game makes one: firewood piles in a pit, covered with soil but for one spot; a firepit
    /// built on the pile at that spot turns into the pit's lid (the game's own TryConstruct does it), and lighting the
    /// lid starts the smouldering. Before lighting, the bot looks for gaps in the cover as the game does: one gap and the
    /// fire eats the wood instead of charring it.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static bool IsFirewoodPile(IBlockAccessor ba, BlockPos p)
        {
            var gs = ba.GetBlockEntity(p) as BlockEntityGroundStorage;
            return gs != null && gs.Inventory[0] != null && !gs.Inventory[0].Empty && gs.Inventory[0].Itemstack.Collectible is ItemFirewood;
        }

        /// <summary>
        /// A firewood pile that is part of a charcoal pit — laid, being laid or covered: its layer is closed all round, within
        /// a pit's size, by firm ground that does not burn (as charcoalpit.py finds a pit). A yard's piles lie open to the
        /// world, a shed's behind planks or a wooden door. Such wood is no store: 23.10 Мирослав (iron lab) laid his pit and
        /// `restock firewood` took 16 back out of it, round and round, «класть ещё 128» never less.
        /// </summary>
        internal static bool InCharcoalPit(IWorldAccessor world, BlockPos pile)
        {
            IBlockAccessor ba = world.BlockAccessor;
            if (!IsFirewoodPile(ba, pile)) return false;
            var seen = new HashSet<long> { Key(pile) };
            var queue = new Queue<BlockPos>();
            queue.Enqueue(pile);
            // 22.11 ямы любого размера до 11×11×11: the game's pit is a cube of 11 at most, so a layer is a pit while its
            // walk stays within 11 cells in x and in z (121 cells); wider is a yard.
            int minX = pile.X, maxX = pile.X, minZ = pile.Z, maxZ = pile.Z;
            while (queue.Count > 0)
            {
                BlockPos p = queue.Dequeue();
                foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                {
                    BlockPos n = p.AddCopy(f);
                    if (seen.Contains(Key(n))) continue;
                    if (ba.GetChunkAtBlockPos(n) == null) return false;
                    Block b = ba.GetBlock(n);
                    if (IsFirewoodPile(ba, n) || b.Id == 0 || b.Replaceable >= 6000 || b is BlockCharcoalPit || b is BlockFirepit)
                    {
                        seen.Add(Key(n));
                        minX = Math.Min(minX, n.X); maxX = Math.Max(maxX, n.X);
                        minZ = Math.Min(minZ, n.Z); maxZ = Math.Max(maxZ, n.Z);
                        if (maxX - minX >= 11 || maxZ - minZ >= 11 || seen.Count > 121) return false;      // open to the world: a yard
                        queue.Enqueue(n);
                        continue;
                    }
                    CombustibleProperties cp = b.GetCombustibleProperties(world, null, n);
                    if (cp != null && cp.BurnDuration > 0) return false;    // planks, logs, a wooden door: a shed
                    if (b.GetLiquidBarrierHeightOnSide(f.Opposite, n) != 1f) return false;     // a fence, a slab: open
                }
            }
            return true;
        }

        /// <summary>
        /// Gaps in a charcoal pit whose lid is at lid (or is to go there): faces of the firewood next to something that
        /// burns or is not a full face, as BlockEntityCharcoalPit.FindHolesInPit sees them. Null if it is too big to walk.
        /// </summary>
        List<BlockPos> PitGaps(BlockPos lid, bool lidTopOpen)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var gaps = new List<BlockPos>();
            var gapKeys = new HashSet<long>();
            var seen = new HashSet<long> { Key(lid) };
            var queue = new Queue<BlockPos>();
            queue.Enqueue(lid);
            int guard = 0;
            while (queue.Count > 0)
            {
                if (++guard > 4000) return null;       // 22.11 ямы любого размера до 11×11×11: 1331 piles and the lid with room
                BlockPos p = queue.Dequeue();
                foreach (BlockFacing f in BlockFacing.ALLFACES)
                {
                    BlockPos n = p.AddCopy(f);
                    if (n.Equals(lid)) continue;
                    if (IsFirewoodPile(ba, n))
                    {
                        if (seen.Add(Key(n))) queue.Enqueue(n);
                        continue;
                    }
                    if (lidTopOpen && p.Equals(lid) && f == BlockFacing.UP) continue;   // the lid's top is closed right after lighting
                    Block nb = ba.GetBlock(n);
                    CombustibleProperties cp = nb.GetCombustibleProperties(sapi.World, null, n);
                    bool burns = cp != null && cp.BurnDuration > 0;
                    if ((burns || nb.GetLiquidBarrierHeightOnSide(f.Opposite, n) != 1f) && gapKeys.Add(Key(n)) && gaps.Count < 256) gaps.Add(n);
                }
            }
            return gaps;
        }

        /// <summary>
        /// charcoal at=[x,y,z]: on the firewood pile under that cell, a firepit (dry grass and four firewood) that the game
        /// turns into the charcoal pit's lid; then, if the cover has no gaps, lights it. Without at: the free cell over a
        /// firewood pile nearest to the bot. check=true only lists the gaps.
        /// </summary>
        /// <summary>
        /// A store (a chest, a basket, a vessel — not a pile on the ground), a fire or a door within 3 cells of the pile at p:
        /// its code and place, or null. A charcoal pit there would burn by the village's stores (07.11 «Железный Брод» №51:
        /// the woodpile by the store taken for a pit — eight piles of the village's firewood).
        /// </summary>
        string StoreNear(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            for (int dx = -3; dx <= 3; dx++)
                for (int dz = -3; dz <= 3; dz++)
                    for (int dy = -2; dy <= 2; dy++)
                    {
                        var q = new BlockPos(p.X + dx, p.Y + dy, p.Z + dz, 0);
                        if (dx == 0 && dz == 0 && dy == 1) continue;        // (the pit's own lid: a firepit on the pile)
                        BlockEntity be = ba.GetBlockEntity(q);
                        Block b = ba.GetBlock(q);
                        string path = b?.Code?.Path ?? "";
                        if ((be is BlockEntityContainer && !(be is BlockEntityGroundStorage)) || b is BlockFirepit || path.StartsWith("door-"))
                            return path + " at " + P(q);
                    }
            return null;
        }

        /// <summary>
        /// The pit's cover closed: every gap of it that is open (air, grass, snow — what a block set there replaces) gets a
        /// block of earth (cobblestone, rock) from the bag; the bag short of them — dug from the top of the ground near, off
        /// the pit. A gap of something that burns (a log, planks) is not filled: CharcoalSkill names it. why[0]: what is
        /// left. 07.11 «Железный Брод» №57.
        /// </summary>
        IEnumerable<object> CoverPitGaps(BlockPos lid, string[] why)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            List<BlockPos> gaps = PitGaps(lid, true);
            if (gaps == null || gaps.Count == 0) yield break;
            var open = new List<BlockPos>();
            foreach (BlockPos g in gaps)
                if (ba.GetBlock(g, BlockLayersAccess.Solid).Replaceable >= 6000) open.Add(g);
            if (open.Count == 0) { why[0] = gaps.Count + " gaps of what burns or is no full face"; yield break; }
            // the lower ones first: a block is set against another
            open.Sort((a, b) => a.Y.CompareTo(b.Y));
            System.Func<ItemStack, bool> earth = st => st != null && st.Class == EnumItemClass.Block && RoofingCode(st.Collectible.Code.Path);
            // (and one more: the lid's top is closed with it right after lighting — CharcoalSkill)
            for (int tries = 0; tries < open.Count + 4 && CountCarried(earth) < open.Count + 1; tries++)
            {
                BlockPos from = null;
                foreach (BlockPos p in FindBlocks(bot.ServerPos.XYZ, 8, 3, b => b.BlockMaterial == EnumBlockMaterial.Soil && b.EntityClass == null, 60))
                {
                    if (Math.Abs(p.X - lid.X) <= 3 && Math.Abs(p.Z - lid.Z) <= 3) continue;      // not the pit's own ground
                    // 22.11 ямы любого размера до 11×11×11: a wide pit's walls and rim lie 5–6 cells from the lid —
                    // ground with a pile within two cells of it is the pit's own too.
                    bool byPile = false;
                    for (int dx = -2; dx <= 2 && !byPile; dx++)
                        for (int dz = -2; dz <= 2 && !byPile; dz++)
                            for (int dy = -2; dy <= 1 && !byPile; dy++)
                                if (IsFirewoodPile(ba, new BlockPos(p.X + dx, p.Y + dy, p.Z + dz, p.dimension))) byPile = true;
                    if (byPile) continue;
                    if (ba.GetBlock(p.UpCopy()).Replaceable < 6000) continue;
                    from = p;
                    break;
                }
                if (from == null) break;
                var digCells = new JArray();
                digCells.Add(new JArray(from.X, from.Y, from.Z));
                string before0 = job.Status;
                IEnumerator<object> dig = DigSkill(new JObject { ["cells"] = digCells }).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!dig.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;
                    }
                    yield return dig.Current;
                }
                job.Status = before0;
            }
            var codes = new List<string>();
            for (int i = 0; i < bag.Count; i++)
            {
                ItemStack st = bag[i].Itemstack;
                if (st == null || !earth(st)) continue;
                for (int k = 0; k < st.StackSize && codes.Count < open.Count; k++) codes.Add(st.Collectible.Code.Path);
            }
            if (codes.Count == 0) { why[0] = "no earth to close " + open.Count + " gaps"; yield break; }
            if (codes.Count >= CountCarried(earth) && codes.Count > 1) codes.RemoveAt(codes.Count - 1);     // the lid's top block kept
            var cells = new JArray();
            for (int i = 0; i < Math.Min(open.Count, codes.Count); i++)
                cells.Add(new JArray(open[i].X, open[i].Y, open[i].Z, codes[i]));          // (new JArray(JArray) would copy, not nest)
            string before = job.Status;
            IEnumerator<object> go = PlaceSkill(new JObject { ["cells"] = cells }).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!go.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    why[0] = f.Message;
                    break;
                }
                yield return go.Current;
            }
            job.Status = before;
            List<BlockPos> left = PitGaps(lid, true);
            if (left != null && left.Count < gaps.Count) Progress("closed " + (gaps.Count - left.Count) + " gap(s) of the charcoal pit with earth" + (left.Count > 0 ? ", " + left.Count + " left" : ""));
        }

        IEnumerable<object> CharcoalSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string forPlayer = ForPlayer(o);
            BlockPos cell = null;
            var at = o["at"] as JArray;
            if (at != null && at.Count >= 3) cell = new BlockPos((int)at[0], (int)at[1], (int)at[2], 0);
            else
            {
                double best = double.MaxValue;
                BlockPos feet = bot.ServerPos.AsBlockPos;
                for (int dx = -8; dx <= 8; dx++)
                {
                    for (int dz = -8; dz <= 8; dz++)
                    {
                        for (int dy = -4; dy <= 3; dy++)
                        {
                            var c = new BlockPos(feet.X + dx, feet.Y + dy, feet.Z + dz, 0);
                            Block b = ba.GetBlock(c, BlockLayersAccess.Solid);
                            if ((b.Id != 0 && !(b is BlockFirepit) && !(b is BlockCharcoalPit)) || !IsFirewoodPile(ba, c.DownCopy())) continue;
                            if (StoreNear(c.DownCopy()) != null) continue;      // the village's woodpile by its store: its stock (№51)
                            double d = dx * dx + dz * dz + dy * dy;
                            if (d < best)
                            {
                                best = d;
                                cell = c;
                            }
                        }
                    }
                }
                if (cell == null) throw new TaskFail("no firewood pile with room on top within 8 m");
            }
            if (!IsFirewoodPile(ba, cell.DownCopy()) && !(ba.GetBlock(cell) is BlockCharcoalPit))
                throw new TaskFail("no firewood pile under " + P(cell));
            List<BlockPos> gaps = PitGaps(cell, true);
            if (gaps == null) throw new TaskFail("the firewood around " + P(cell) + " is more than the game takes for one pit");
            if ((bool?)o["check"] ?? false)
            {
                job.Status = gaps.Count == 0 ? "the pit is closed all round: ready to light" : "gaps in the cover (" + gaps.Count + "): " + GapList(gaps);
                yield break;
            }
            if (gaps.Count > 0)
            {
                var covered = new string[1];
                foreach (object s in CoverPitGaps(cell, covered)) yield return s;          // earth into the open gaps (№57)
                gaps = PitGaps(cell, true) ?? gaps;
            }
            if (gaps.Count > 0) throw new TaskFail("the pit is not closed: " + gaps.Count + " gaps (" + GapList(gaps) + "); cover them with soil first, else the wood burns away");
            string why = WorkBlocked(cell, forPlayer);
            if (why != null) throw new TaskFail(why);
            // The lid: a firepit built on the pile becomes it.
            if (!(ba.GetBlock(cell) is BlockCharcoalPit))
            {
                if (!(ba.GetBlock(cell) is BlockFirepit))
                {
                    foreach (object s in Gather("dry grass", Matcher("drygrass"), 1)) yield return s;
                }
                foreach (object s in Gather("firewood", IsFirewood, 4)) yield return s;
                foreach (object s in ReachFor(cell)) yield return s;
                // A hatch over the chimney (the chamber at the base, 17.10): opened to reach in, as a player does; shut
                // again once the pit burns (below).
                BEBehaviorTrapDoor hatch = LidHatch(cell);
                if (hatch != null && !hatch.Opened)
                {
                    FaceTowards(new Vec3d(cell.X + 0.5, cell.Y + 1, cell.Z + 0.5));
                    PlayAnim("interactstatic");
                    yield return 0.4;
                    StopAnim("interactstatic");
                    hatch.ToggleDoorState(null, true);
                    Progress("opened the hatch at " + P(cell.UpCopy()));
                }
                FaceTowards(new Vec3d(cell.X + 0.5, cell.Y, cell.Z + 0.5));
                if (!(ba.GetBlock(cell) is BlockFirepit))
                {
                    PlayAnim("interactstatic");
                    yield return 0.5;
                    StopAnim("interactstatic");
                    Block c1 = sapi.World.GetBlock(new AssetLocation("game:firepit-construct1"));
                    ba.SetBlock(c1.BlockId, cell);
                    int gi = BagFind(Matcher("drygrass"));
                    bag[gi].TakeOut(1);
                    bag[gi].MarkDirty();
                    SaveBag();
                    sapi.World.PlaySoundAt(PlantPlaceSound, cell, -0.5, null);
                }
                for (int k = 0; k < 6 && ba.GetBlock(cell) is BlockFirepit; k++)
                {
                    int wi = BagFind(IsFirewood);
                    if (wi < 0) throw new TaskFail("ran out of firewood for the lid");
                    PlayAnim("interactstatic");
                    yield return 0.5;
                    StopAnim("interactstatic");
                    var fpBlock = (BlockFirepit)ba.GetBlock(cell);
                    if (!fpBlock.TryConstruct(sapi.World, cell, bag[wi].Itemstack.Collectible, null)) throw new TaskFail("the firepit would not take the firewood");
                    bag[wi].TakeOut(1);
                    bag[wi].MarkDirty();
                    SaveBag();
                    yield return 0.3;
                }
                if (!(ba.GetBlock(cell) is BlockCharcoalPit)) throw new TaskFail("the firepit at " + P(cell) + " did not turn into a charcoal pit (is the pile under it firewood?)");
                Progress("the charcoal pit's lid is in place at " + P(cell));
            }
            var pit = ba.GetBlockEntity(cell) as BlockEntityCharcoalPit;
            if (pit == null) throw new TaskFail("no charcoal pit at " + P(cell));
            if (pit.Lit)
            {
                job.Status = "the charcoal pit at " + P(cell) + " is lit already";
                yield break;
            }
            bool lit = false;
            int catches = 0;
            foreach (object s in Ignite(cell, () =>
            {
                var ig = ba.GetBlock(cell) as IIgnitable;
                if (ig == null) return false;
                EnumHandling h = EnumHandling.PassThrough;
                ig.OnTryIgniteBlockOver(bot, cell, 3.2f, ref h);
                var p2 = ba.GetBlockEntity(cell) as BlockEntityCharcoalPit;
                return p2 != null && p2.Lit;
            }, ok => lit = ok, n => catches = n)) yield return s;
            // The pit is closed right by now (the gaps were looked at above). A firestarter is drilled till it catches (Clay.cs
            // Ignite, up to IgniteDrills; 16 drills missed now and then — 23.10 stand, 16.11 «Проба»).
            if (!lit)
            {
                throw new TaskFail(catches > 0 ? "the charcoal pit would not light though the cover is closed all round"
                    : "the firestarter did not catch in " + IgniteDrills + " drills (one in four takes); the pit is closed all round and the lid is in place: give charcoal again, or light it with a lit torch");
            }
            // Closed on top before the warm-up ends (half a game hour), as the game wants: else it burns open.
            BlockPos top = cell.UpCopy();
            System.Func<ItemStack, bool> cover = st => st != null && st.Block != null && (st.Block.BlockMaterial == EnumBlockMaterial.Soil
                || st.Block.BlockMaterial == EnumBlockMaterial.Stone) && st.Block.GetCombustibleProperties(sapi.World, null, top) == null
                && !st.Block.HasBehavior("UnstableFalling", sapi.ClassRegistry);
            // A hatch over the lid closes it as a player shuts it — never soil into the hatch's place.
            BEBehaviorTrapDoor lidHatch = LidHatch(cell);
            if (lidHatch != null && lidHatch.Opened)
            {
                if (AnyoneIn(top)) foreach (object s in MoveOutOf(top, null)) yield return s;
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                lidHatch.ToggleDoorState(null, false);
                Progress("shut the hatch at " + P(top));
            }
            Block topNow = ba.GetBlock(top);
            if (topNow.GetLiquidBarrierHeightOnSide(BlockFacing.DOWN, top) != 1f)
            {
                if (AnyoneIn(top)) foreach (object s in MoveOutOf(top, null)) yield return s;
                if (!Equip(cover)) throw new TaskFail("lit, but I have no soil or stone to close the lid's top at " + P(top) + ": close it within a minute!");
                PlayAnim("interactstatic");
                yield return 0.3;
                StopAnim("interactstatic");
                if (AnyoneIn(top)) throw new TaskFail("lit, but someone stands on the lid at " + P(top) + ": close it within a minute!");
                ItemSlot hand = bot.RightHandItemSlot;
                ItemStack one = hand.TakeOut(1);
                hand.MarkDirty();
                ba.SetBlock(one.Block.BlockId, top, one);
                ba.TriggerNeighbourBlockUpdate(top);
                if (one.Block.Sounds != null && one.Block.Sounds.Place.Location != null) sapi.World.PlaySoundAt(one.Block.Sounds.Place, top, 0, null);
                SyncGear();
                SaveBag();
            }
            List<BlockPos> left = PitGaps(cell, false);
            RecordWork("charcoal", cell, "firewood smouldering", 18.5);   // told when it has burnt down (Ready.cs)
            job.Status = "the charcoal pit at " + P(cell) + " is lit and closed: it warms up for half a game hour, then smoulders (about " + N(RealMinutes(18.5)) + " min)"
                + (left != null && left.Count > 0 ? "; still open at " + GapList(left) + "!" : "") + "; " + CarriedText();
        }

        /// <summary>The trapdoor right over a charcoal pit's lid, if there is one (a chamber's chimney under a hatch).</summary>
        BEBehaviorTrapDoor LidHatch(BlockPos lid)
        {
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(lid.UpCopy());
            return be == null ? null : be.GetBehavior<BEBehaviorTrapDoor>();
        }

        static string GapList(List<BlockPos> gaps)
        {
            var sb = new System.Text.StringBuilder();
            for (int i = 0; i < gaps.Count && i < 8; i++)
            {
                if (i > 0) sb.Append("; ");
                sb.Append(P(gaps[i]));
            }
            if (gaps.Count > 8) sb.Append("; ...");
            return sb.ToString();
        }
    }
}
