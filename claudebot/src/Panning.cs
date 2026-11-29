using System;
using System.Collections.Generic;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Panning like a player: the pan takes one layer (1/8 of a block) of gravel, sand or bony soil with open air
    /// above, the bot stands in water and pans for 4 seconds, and the game's own BlockPan decides what turns up
    /// (stones, flint, copper and gold nuggets...). The pan never wears out. TryTakeMaterial and
    /// OnHeldInteractStop work without a player; only the held-use steps in between need one, and those the
    /// bot plays itself (animation, sound, particles).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static readonly MethodInfo PanTake = typeof(BlockPan).GetMethod("TryTakeMaterial", BindingFlags.NonPublic | BindingFlags.Instance);
        static readonly AssetLocation PanningSound = new AssetLocation("game:sounds/player/panning");

        static bool Pannable(Block b) => b != null && b.Id != 0 && b.Attributes != null && b.Attributes["pannable"].AsBool(false);

        /// <summary>Water in the cell of the bot's feet (the physics' FeetInLiquid is only updated when it moves).</summary>
        bool InWater()
        {
            Block f = sapi.World.BlockAccessor.GetBlock(bot.ServerPos.AsBlockPos, BlockLayersAccess.Fluid);
            return f != null && f.Id != 0 && f.Code != null && f.Code.Path.StartsWith("water");
        }

        /// <summary>Water the bot can stand in with its feet wet: water in the cell, firm ground below, no solid block at the head.</summary>
        bool WadingSpot(BlockPos c)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block fluid = ba.GetBlock(c, BlockLayersAccess.Fluid);
            if (fluid == null || fluid.Id == 0 || fluid.Code == null || !fluid.Code.Path.StartsWith("water")) return false;
            if (FullCube(ba.GetBlock(c, BlockLayersAccess.Solid))) return false;
            if (!FullCube(ba.GetBlock(c.DownCopy(), BlockLayersAccess.Solid))) return false;
            return !FullCube(ba.GetBlock(c.UpCopy(), BlockLayersAccess.Solid));
        }

        /// <summary>
        /// A pannable block from the bag (bony soil, gravel, sand) set on firm ground within 6 blocks of the bot (a bot panning stands in the pond: the bank may be a few steps off), open air
        /// above — the pan takes its material only from a block standing in the world. The cell nearest the bot. Null: none
        /// carried, or no cell to put it on.
        /// </summary>
        BlockPos LayPannable(System.Func<Block, bool> material, string forPlayer)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int bi = BagFind(st => st != null && st.Block != null && material(st.Block));
            if (bi < 0) return null;
            Vec3d me = bot.ServerPos.XYZ;
            int cx = (int)Math.Floor(me.X), cy = (int)Math.Floor(me.Y), cz = (int)Math.Floor(me.Z);
            BlockPos best = null;
            double bd = double.MaxValue;
            for (int dx = -6; dx <= 6; dx++)
                for (int dz = -6; dz <= 6; dz++)
                    for (int dy = -3; dy <= 3; dy++)       // (the bot wading is a block or two under the bank's top)
                    {
                        if (dx == 0 && dz == 0) continue;
                        var c = new BlockPos(cx + dx, cy + dy, cz + dz, 0);
                        double d = Sq(dx) + Sq(dz) + Sq(dy) * 2;
                        if (d >= bd) continue;
                        Block here = ba.GetBlock(c, BlockLayersAccess.Solid);
                        if (here.Id != 0 && !here.IsReplacableBy(bag[bi].Itemstack.Block)) continue;
                        Block fluid = ba.GetBlock(c, BlockLayersAccess.Fluid);
                        if (fluid != null && fluid.Id != 0) continue;
                        if (!FullCube(ba.GetBlock(c.DownCopy(), BlockLayersAccess.Solid))) continue;
                        if (ba.GetBlock(c.UpCopy()).Id != 0) continue;
                        if (WorkBlocked(c, forPlayer) != null) continue;
                        bd = d;
                        best = c;
                    }
            if (best == null) return null;
            Block laid = bag[bi].Itemstack.Block;
            ItemStack one = bag[bi].Itemstack.Clone();
            one.StackSize = 1;
            FaceTowards(new Vec3d(best.X + 0.5, best.Y + 0.5, best.Z + 0.5));
            PlayAnim("interactstatic");
            ba.SetBlock(laid.BlockId, best, one);
            ba.TriggerNeighbourBlockUpdate(best);
            if (laid.Sounds != null && laid.Sounds.Place.Location != null) sapi.World.PlaySoundAt(laid.Sounds.Place, best, 0, null);
            bag[bi].TakeOut(1);
            bag[bi].MarkDirty();
            SaveBag();
            Progress("laid " + laid.Code.ToShortString() + " down at " + P(best) + " to pan it");
            StopAnim("interactstatic");
            return best;
        }

        /// <summary>
        /// Pans n loads (what=gravel|sand|bonysoil, or any pannable ground) taken around a point (or the bot),
        /// washing them in the nearest water where the bot can stand. What turns up the bot picks up on the spot.
        /// </summary>
        IEnumerable<object> PanSkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            string what = (string)o["what"];
            System.Func<Block, bool> material = what == null ? (System.Func<Block, bool>)Pannable : (b => Pannable(b) && BlockMatcher(what)(b));
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            int r = Math.Min(16, (int?)o["r"] ?? 10);
            int n = Math.Max(1, Math.Min(200, (int?)o["n"] ?? 8));
            string forPlayer = ForPlayer(o);
            if (PanTake == null) throw new TaskFail("the game's pan has changed: no TryTakeMaterial");
            foreach (object s in Fetch("pan-")) yield return s;
            ItemSlot slot = bot.RightHandItemSlot;
            var pan = slot.Empty ? null : slot.Itemstack.Block as BlockPan;
            if (pan == null) throw new TaskFail("I have no pan in hand");
            // A pan still loaded from the last time skips the taking — the one step that walked to the place: to the place
            // first, then the water is looked for there (13.10 Добрыня, his pan full from the last job, failed «no water to
            // stand in within 12 m» at all eight spots of the village in 36 s — the water was looked for where he stood).
            if (pan.GetBlockMaterialCode(slot.Itemstack) != null && Sq(bot.ServerPos.X - center.X) + Sq(bot.ServerPos.Z - center.Z) > Sq(r + 4))
            {
                foreach (object s in WalkTo(center, Math.Max(2, r / 2))) yield return s;
                slot = bot.RightHandItemSlot;
                if (slot.Empty || !(slot.Itemstack.Block is BlockPan)) throw new TaskFail("my pan is gone");
            }
            Dictionary<string, int> before = Carried();
            var skip = new HashSet<long>();
            int panned = 0;
            string stopped = null;
            for (int guard = 0; guard < n * 4 + 10 && panned < n && stopped == null; guard++)
            {
                slot = bot.RightHandItemSlot;
                if (slot.Empty || !(slot.Itemstack.Block is BlockPan)) { stopped = "my pan is gone"; break; }
                if (pan.GetBlockMaterialCode(slot.Itemstack) == null)
                {
                    // A layer of ground with nothing on top, nearest first.
                    Vec3d me = bot.ServerPos.XYZ;
                    BlockPos src = null;
                    double best = double.MaxValue;
                    foreach (BlockPos p in FindBlocks(center, r, 6, material, 256))
                    {
                        if (skip.Contains(Key(p)) || ba.GetBlock(p.UpCopy()).Id != 0 || WorkBlocked(p, forPlayer) != null) continue;
                        double d = Sq(p.X + 0.5 - me.X) + Sq(p.Y + 0.5 - me.Y) + Sq(p.Z + 0.5 - me.Z);
                        if (d < best)
                        {
                            best = d;
                            src = p;
                        }
                    }
                    // None lies in the open: the ground carried in the bag (15.11 «Проба», e140: Ульяна, three bony soils in her bag
                    // — «no bonysoil with open air above», and no way to wash them) is set down on firm ground nearby, as a
                    // player sets a block and then pans it a layer at a time.
                    if (src == null && BagFind(st => st != null && st.Block != null && material(st.Block)) >= 0)
                    {
                        src = LayPannable(material, forPlayer);
                        if (src != null) yield return 0.4;
                    }
                    if (src == null) { stopped = "no " + (what ?? "gravel or sand") + " with open air above within " + r + " m, none in my bag to lay down"; break; }
                    if (!CanHit(src))
                    {
                        string fail = null;
                        IEnumerator<object> walk = ReachFor(src).GetEnumerator();
                        while (true)
                        {
                            try
                            {
                                if (!walk.MoveNext()) break;
                            }
                            catch (TaskFail f)
                            {
                                fail = f.Message;
                                break;
                            }
                            yield return walk.Current;
                        }
                        if (fail != null || !CanHit(src)) { skip.Add(Key(src)); continue; }
                    }
                    FaceTowards(new Vec3d(src.X + 0.5, src.Y + 0.9, src.Z + 0.5));
                    PlayAnim("interactstatic");
                    yield return 0.5;
                    StopAnim("interactstatic");
                    PanTake.Invoke(pan, new object[] { slot, bot, src });
                    slot.MarkDirty();
                    SyncGear();
                    if (pan.GetBlockMaterialCode(slot.Itemstack) == null) { skip.Add(Key(src)); continue; }
                }
                // Into the water: the nearest wading spot, shallow first.
                if (!InWater())
                {
                    Vec3d me = bot.ServerPos.XYZ;
                    BlockPos wade = null;
                    double best = double.MaxValue;
                    int cx = (int)Math.Floor(me.X), cy = (int)Math.Floor(me.Y), cz = (int)Math.Floor(me.Z);
                    for (int dx = -12; dx <= 12; dx++)
                    {
                        for (int dz = -12; dz <= 12; dz++)
                        {
                            for (int dy = -3; dy <= 2; dy++)
                            {
                                var c = new BlockPos(cx + dx, cy + dy, cz + dz, 0);
                                double d = Sq(dx) + Sq(dz) + Sq(dy) * 2;
                                if (d >= best || skip.Contains(Key(c)) || !WadingSpot(c)) continue;
                                best = d;
                                wade = c;
                            }
                        }
                    }
                    if (wade == null) { stopped = "no water to stand in within 12 m"; break; }
                    string fail = null;
                    IEnumerator<object> walk = WalkTo(new Vec3d(wade.X + 0.5, wade.Y, wade.Z + 0.5), 0.5).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            fail = f.Message;
                            break;
                        }
                        yield return walk.Current;
                    }
                    // The last step right into the water cell: the path ends at the bank.
                    var ok = new bool[1];
                    foreach (object s in StepTo(new Vec3d(wade.X + 0.5, wade.Y, wade.Z + 0.5), 0.25, 3, ok)) yield return s;
                    yield return 0.3;
                    if (!InWater()) { skip.Add(Key(wade)); continue; }
                }
                // Four seconds of swirling, as the game's held use: the drop comes after 3.4 s.
                string load = pan.GetBlockMaterialCode(slot.Itemstack);
                Block mat = load == null ? null : sapi.World.GetBlock(new AssetLocation(load.Contains(":") ? load : "game:" + load));
                PlayAnim("panning", 1.5f);
                sapi.World.PlaySoundAt(PanningSound, bot, null, true, 8, 0.5f);
                for (int t = 0; t < 8; t++)
                {
                    if (mat != null && t >= 1)
                    {
                        Vec3d at = bot.ServerPos.XYZ.Add(Math.Sin(bot.ServerPos.Yaw) * 0.4, 0.6, Math.Cos(bot.ServerPos.Yaw) * 0.4);
                        sapi.World.SpawnCubeParticles(bot.ServerPos.AsBlockPos, at, 0.15f, 2, 0.3f);
                    }
                    yield return 0.5;
                }
                StopAnim("panning");
                pan.OnHeldInteractStop(4f, slot, bot, null, null);       // the game: one find or nothing, at the bot's feet
                slot.MarkDirty();
                SyncGear();
                panned++;
                yield return 0.6;
                if (panned % 4 == 0) Progress("panned " + panned + " of " + n + "; got so far: " + Gained(before));
            }
            if (panned == 0) throw new TaskFail(stopped ?? "panned nothing");
            job.Status = "panned " + panned + " loads" + (stopped != null ? " (" + stopped + ")" : "") + "; got " + Gained(before) + "; " + CarriedText();
        }
    }
}
