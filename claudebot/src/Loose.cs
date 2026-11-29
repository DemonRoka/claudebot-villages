using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Loose ground and snow in winter (23.10: «очень много проблем у ботов начинается зимой: сыпучие блоки снега
    /// постоянно ломают им логику копания и иногда передвижения; та же ситуация с гравием»).
    ///
    /// Gravel, sand, a layer of snow and a snow block are UnstableFalling: taken from under, they become an
    /// EntityBlockFalling, and the server moves an entity only near a player (IsTracked). Without one the slide hangs in
    /// the air over the pit for good — the residents do not see it as a block — and comes down all at once when a player
    /// walks up, into the pit and onto whoever is in it. Every dig of the mod (DigBlock) therefore ends here: the loose
    /// neighbours get the change a player's break gives them, and what starts falling with no player near lands at once
    /// by the game's own rules (EntityBlockFalling.OnFallToGround): down to the first box, snow into snow, a roll to the
    /// side where there is room, the block set and its neighbours told.
    ///
    /// Snow cover: in winter a fence, a gate, a roof, a slab, a stone path, grass, a sapling turn into their «cover: snow»
    /// variant (…-snow, -snow2, -snow3; the game's Block.notSnowCovered). Bare() is the one place that says it is the
    /// same block.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>The block as set, without the snow fallen on it since (the game's own notSnowCovered).</summary>
        static Block Bare(Block b) => b == null || b.notSnowCovered == null ? b : b.notSnowCovered;

        /// <summary>The same block but for snow on it: what a plan set, a sapling, a path stone.</summary>
        static bool SameUnderSnow(Block a, Block b) => a != null && b != null && (a.Id == b.Id || Bare(a).Id == Bare(b).Id);

        static bool Loose(Block b) => b != null && b.Id != 0 && b.GetBehavior<BlockBehaviorUnstableFalling>() != null;

        static bool NoBoxes(IBlockAccessor ba, BlockPos p)
        {
            Cuboidf[] boxes = ba.GetMostSolidBlock(p).GetCollisionBoxes(ba, p);
            return boxes == null || boxes.Length == 0;
        }

        /// <summary>
        /// After a block is gone: its loose neighbours (above and beside) take the change as after a player's break, the
        /// slides land. Water and the rest are left as the mod's digs always left them.
        /// </summary>
        IEnumerable<object> LooseAfter(BlockPos gone)
        {
            bool any = WakeLoose(gone);
            if (!any && NoFallingNear(MidOf(gone), 8, 8)) yield break;
            foreach (object s in LooseSettle(MidOf(gone), 8, 8)) yield return s;
        }

        /// <summary>
        /// The game starts a slide on the next tick (a queued task); a landed one tells its neighbours, which may slide in
        /// turn — rounds until nothing more is falling near. hr, vr: how far round and up and down (a felled crown: 16 and 32).
        /// </summary>
        IEnumerable<object> LooseSettle(Vec3d at, float hr, float vr)
        {
            for (int round = 0; round < 24; round++)
            {
                yield return 0.15;
                if (SettleFalling(at, hr, vr) == 0 && NoFallingNear(at, hr, vr)) break;
            }
        }

        /// <summary>The same for code that cannot wait (a doorway cleared mid-step): rounds on the server's clock.</summary>
        void SettleSoon(BlockPos p)
        {
            Vec3d at = MidOf(p);
            foreach (int ms in new[] { 200, 450, 800, 1300 })
                sapi.Event.RegisterCallback(dt => { if (bot != null) SettleFalling(at, 8, 8); }, ms);
        }

        /// <summary>The loose neighbours of a cell emptied by hand (snow off a doorstep) take the change, as after a player.</summary>
        bool WakeLoose(BlockPos gone)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            bool any = false;
            foreach (BlockFacing f in BlockFacing.ALLFACES)
            {
                if (f == BlockFacing.DOWN) continue;
                BlockPos n = gone.AddCopy(f);
                Block b = ba.GetBlock(n, BlockLayersAccess.Solid);
                if (!Loose(b)) continue;
                any = true;
                try { b.OnNeighbourBlockChange(sapi.World, n, gone); }
                catch (Exception e) { Log("loose: the " + b.Code.ToShortString() + " at " + P(n) + " did not take the change (" + e.Message + ")"); }
            }
            return any;
        }

        /// <summary>
        /// A drift where one would stand: snow (a snow block, deep layers) in the cell, firm ground under it and nothing but
        /// snow or air above — a doorstep or a passage a player shovels clear, not a wall.
        /// </summary>
        bool Drifted(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
            if (!Loose(b) || b.BlockMaterial != EnumBlockMaterial.Snow) return false;
            if (LowFloorTop(p) >= 0) return false;                      // a layer of snow: one stands in it already
            if (Free(p.DownCopy())) return false;                       // firm ground under it
            BlockPos head = p.UpCopy();
            return Free(head) || ba.GetBlock(head, BlockLayersAccess.Solid).BlockMaterial == EnumBlockMaterial.Snow;
        }

        bool NoFallingNear(Vec3d at, float hr, float vr)
        {
            foreach (Entity e in sapi.World.GetEntitiesAround(at, hr, vr, en => en is EntityBlockFalling && en.Alive && en.IsTracked == 0
                && ((EntityBlockFalling)en).blockEntityAttributes == null))
                return false;                                         // one with contents is the game's: not waited for
            return true;
        }

        /// <summary>
        /// Loose blocks set falling come down here when no player is near (15.10 SB11: a gravel hill across a road stood
        /// «terrain is already falling» for ever; 22.10 a resident's pit under snow). Each lands as the game lands it.
        /// Returns how many landed. One with contents (a block entity) is left to the game.
        /// </summary>
        int SettleFalling(Vec3d at, float hr, float vr = -1)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int landed = 0;
            if (vr < 0) vr = hr;
            foreach (Entity e in sapi.World.GetEntitiesAround(at, hr, vr, en => en is EntityBlockFalling && en.Alive && en.IsTracked == 0))
            {
                var fb = (EntityBlockFalling)e;
                if (fb.blockEntityAttributes != null) continue;
                Block block = fb.Block;
                if (block != null && block.Id != 0)
                {
                    // The game takes the block out of the world as the slide starts; an entity never ticked may not have.
                    if (fb.initialPos != null && ba.GetBlock(fb.initialPos, BlockLayersAccess.Solid).Id == block.Id) ba.SetBlock(0, fb.initialPos);
                    var start = new BlockPos((int)Math.Floor(e.ServerPos.X), (int)Math.Floor(e.ServerPos.Y + 0.05), (int)Math.Floor(e.ServerPos.Z), 0);
                    LandFalling(block, start, fb.WatchedAttributes.GetBool("canFallSideways", false));
                    if (fb.initialPos != null) ba.TriggerNeighbourBlockUpdate(fb.initialPos);     // what rested on it goes next
                    landed++;
                }
                fb.Die(EnumDespawnReason.Removed);
            }
            return landed;
        }

        /// <summary>EntityBlockFalling.OnFallToGround, at once: where the block comes to rest and what it becomes there.</summary>
        void LandFalling(Block block, BlockPos q, bool sideways)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int last = -1;
            BlockPos final = q.Copy();
            for (int hop = 0; hop < 12; hop++)
            {
                for (int guard = 0; guard < 256 && final.Y > 1; guard++)
                {
                    BlockPos down = final.DownCopy();
                    if (ba.GetChunkAtBlockPos(down) == null || !NoBoxes(ba, down)) break;
                    final = down;
                }
                // Onto a low box (a layer of snow, a slab) the block rests inside that cell.
                BlockPos under = final.DownCopy();
                Cuboidf[] ub = ba.GetMostSolidBlock(under).GetCollisionBoxes(ba, under);
                float top = 0;
                if (ub != null) foreach (Cuboidf c in ub) top = Math.Max(top, c.Y2);
                if (ub != null && ub.Length > 0 && top < 0.99f) final = under;
                Block there = ba.GetMostSolidBlock(final);
                if (there.CanAcceptFallOnto(sapi.World, final, block, null))
                {
                    there.OnFallOnto(sapi.World, final.Copy(), block, null);          // snow on snow: the layers add up
                    ba.TriggerNeighbourBlockUpdate(final);
                    return;
                }
                if (!sideways) break;
                int moved = -1;
                for (int k = 0; k < 4; k++)
                {
                    int i = (int)(((uint)(final.X * 31 + final.Z * 17 + hop * 7) + k) % 4);
                    BlockFacing f = BlockFacing.HORIZONTALS[i];
                    if (last >= 0 && f.Opposite.Index == last) continue;
                    BlockPos side = final.AddCopy(f);
                    if (ba.GetChunkAtBlockPos(side) == null) continue;
                    if (ba.GetMostSolidBlock(side).Replaceable >= 6000 && ba.GetMostSolidBlock(side.DownCopy()).Replaceable >= 6000)
                    {
                        moved = f.Index;
                        final = side;
                        break;
                    }
                }
                if (moved < 0) break;
                last = moved;
            }
            for (int hop = 0; hop < 4; hop++)
            {
                Block there = ba.GetMostSolidBlock(final);
                if (there.Id != 0 && block.BlockMaterial == EnumBlockMaterial.Snow)
                {
                    // Snow into a cell with something in it: that thing's snowier variant (grass, a fence), else it melts away.
                    Block snowier = there.GetSnowCoveredVariant(final, there.snowLevel + 1);
                    if (snowier != null && snowier.Id != there.Id) ba.ExchangeBlock(snowier.Id, final);
                    return;
                }
                if (there.IsReplacableBy(block))
                {
                    ba.SetBlock(block.BlockId, final);
                    ba.MarkBlockDirty(final);
                    ba.TriggerNeighbourBlockUpdate(final);
                    LiftOutOf(final, block);
                    return;
                }
                if (there.Replaceable < 6000) { final.Y++; continue; }
                break;
            }
            ItemStack[] drops = block.GetDrops(sapi.World, final, null);         // nowhere to rest: as the game, its drops
            if (drops != null)
                foreach (ItemStack s in drops)
                    if (s != null) sapi.World.SpawnItemEntity(s, new Vec3d(final.X + .5, final.Y + .5, final.Z + .5));
        }

        /// <summary>
        /// A resident whose body the landed block now fills climbs out on top of it, as a player scrambles up out of a
        /// slide; a player near would have had the game's own fall.
        /// </summary>
        void LiftOutOf(BlockPos filled, Block landed)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Cuboidf[] lb = landed.GetCollisionBoxes(ba, filled);
            float high = 0;
            if (lb != null) foreach (Cuboidf c in lb) high = Math.Max(high, c.Y2);
            if (high <= 0.5f) return;                                  // a layer of snow: one stands in it
            foreach (Entity e in sapi.World.GetEntitiesAround(MidOf(filled), 2, 3, x => x is EntityPlayerBot && x.Alive))
            {
                Vec3d f = e.ServerPos.XYZ;
                if ((int)Math.Floor(f.X) != filled.X || (int)Math.Floor(f.Z) != filled.Z) continue;
                int feet = (int)Math.Floor(f.Y + 0.01);
                if (feet != filled.Y && feet + 1 != filled.Y) continue;
                for (int y = filled.Y + 1; y <= filled.Y + 3; y++)
                {
                    var p = new BlockPos(filled.X, y, filled.Z, 0);
                    if (!NoBoxes(ba, p) || !NoBoxes(ba, p.UpCopy())) continue;
                    Cuboidf[] ub = ba.GetMostSolidBlock(p.DownCopy()).GetCollisionBoxes(ba, p.DownCopy());
                    float top = 0;
                    if (ub != null) foreach (Cuboidf c in ub) top = Math.Max(top, c.Y2);
                    e.TeleportToDouble(f.X, y - 1 + top, f.Z);
                    break;
                }
            }
        }

        /// <summary>
        /// Loose cover lying on a cell to be dug, as a player sees it: the snow on the ground, a shallow bed of gravel or
        /// sand open to the sky. Top first — taken from under, it would fall into the pit (and with no player near, hang
        /// over it). Deep loose ground or loose under a roof is left to fall and land (LooseAfter).
        /// </summary>
        List<BlockPos> LooseCover(BlockPos target)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var run = new List<BlockPos>();
            BlockPos q = target.UpCopy();
            for (int i = 0; i < 4; i++, q = q.UpCopy())
            {
                Block b = ba.GetBlock(q, BlockLayersAccess.Solid);
                if (!Loose(b)) break;
                run.Add(q.Copy());
            }
            if (run.Count == 0) return run;
            bool snowOnly = true;
            foreach (BlockPos p in run) if (ba.GetBlock(p, BlockLayersAccess.Solid).BlockMaterial != EnumBlockMaterial.Snow) snowOnly = false;
            if (snowOnly && run.Count <= 2) { run.Reverse(); return run; }
            if (run.Count > 3 || !NoBoxes(ba, q)) return new List<BlockPos>();
            run.Reverse();
            return run;
        }

        /// <summary>Snow brushed off a cell by hand or with the shovel, as at a doorway (no snowballs into the bag).</summary>
        IEnumerable<object> BrushSnow(BlockPos p)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block b = ba.GetBlock(p, BlockLayersAccess.Solid);
            if (b.BlockMaterial != EnumBlockMaterial.Snow) yield break;
            FaceTowards(new Vec3d(p.X + 0.5, p.Y + 0.2, p.Z + 0.5));
            PlayAnim("breakhand");
            yield return 0.3 + 0.1 * Math.Min(7, b.Resistance);
            StopAnim("breakhand");
            if (ba.GetBlock(p, BlockLayersAccess.Solid).Id != b.Id) yield break;
            ba.SetBlock(0, p);
            ba.MarkBlockDirty(p);
            sapi.World.PlaySoundAt(SnowSound, p, 0, null);
            foreach (object s in LooseAfter(p)) yield return s;
        }
    }
}
