using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    // One visible block / one checked step. Selection and mine plans live in minework.py.
    public partial class ClaudeBotSystem
    {
        BlockPos MinePos(JToken a)
        {
            var p = a as JArray;
            if (p == null || p.Count != 3) throw new TaskFail("mine: expected [x,y,z]");
            return new BlockPos((int)p[0], (int)p[1], (int)p[2], 0);
        }

        bool MineNatural(Block b)
        {
            string c = b.Code == null ? "" : b.Code.Path;
            return c.StartsWith("rock-") || c.StartsWith("ore-") || c.StartsWith("halite-");
        }

        bool MineCover(Block b)
        {
            string c = b.Code == null ? "" : b.Code.Path;
            return c.StartsWith("soil-") || c.StartsWith("forestfloor-")
                || (c.StartsWith("gravel-") && FullCube(b));
        }

        bool MineClutter(Block b)
        {
            string c = b.Code == null ? "" : b.Code.Path;
            return c.StartsWith("fern-") || c.StartsWith("tallgrass-") || c.StartsWith("loosestick-");
        }

        bool MineBackfill(ItemStack st)
        {
            Block b = st.Collectible as Block;
            return b != null && b.Code.Path.StartsWith("soil-") && FullCube(b)
                && b.GetBehavior<BlockBehaviorUnstableFalling>() == null;
        }

        string MineProtected(BlockPos p)
        {
            string blocked = WorkBlocked(p, null); // Even the administrator's claim is not mining permission.
            if (blocked != null) return blocked;
            try
            {
                string dir = Path.Combine(GamePaths.DataPath, "claudebots");
                string file = Path.Combine(dir, "buildings.json");
                if (!File.Exists(file)) return "mine: building registry missing";
                foreach (JObject e in (JArray)JObject.Parse(File.ReadAllText(file))["boxes"])
                {
                    var b = e["box"] as JArray;
                    if (b == null || b.Count != 6) return "mine: malformed building registry";
                    if (p.X >= (int)b[0] - 10 && p.X <= (int)b[3] + 10 && p.Z >= (int)b[2] - 10 && p.Z <= (int)b[5] + 10)
                        return "mine: within 10 blocks of a protected building";
                }
                file = Path.Combine(dir, "village.json");
                if (!File.Exists(file)) return "mine: village registry missing";
                JObject board = JObject.Parse(File.ReadAllText(file));
                foreach (JToken t in board.Descendants())
                {
                    var prop = t as JProperty;
                    var a = prop == null ? null : prop.Value as JArray;
                    if (a == null) continue;
                    if (prop.Name == "center" && a.Count == 2 && Math.Abs(p.X - (int)a[0]) < 40 && Math.Abs(p.Z - (int)a[1]) < 40)
                        return "mine: village centre protected";
                    if (prop.Name == "box" && a.Count == 4 && p.X >= (int)a[0] - 10 && p.X <= (int)a[2] + 10 && p.Z >= (int)a[1] - 10 && p.Z <= (int)a[3] + 10)
                        return "mine: protected plot";
                }
            }
            catch (Exception) { return "mine: cannot read protection registries"; }
            // Safety-only column check: never disclose the contents of hidden rock.
            var ba = sapi.World.BlockAccessor;
            int top = ba.GetRainMapHeightAt(p.X, p.Z) + 2;
            for (int y = p.Y; y <= top; y++)
            {
                var q = new BlockPos(p.X, y, p.Z, 0);
                if (ba.GetChunkAtBlockPos(q) == null) return "mine: column not loaded";
                if (WorkBlocked(q, null) != null) return "mine: claim or reinforcement above";
                string c = ba.GetBlock(q, BlockLayersAccess.Solid).Code.Path;
                if (c.StartsWith("stonepath") || c.StartsWith("farmland") || c.StartsWith("crop-") || c.StartsWith("slantedroofing")
                    || c.StartsWith("log-placed") || c.StartsWith("planks") || c.StartsWith("door-") || c.StartsWith("bed-")
                    || c.StartsWith("wattle") || c.StartsWith("woodenfence") || c.StartsWith("cobblestone") || c.StartsWith("stonebricks")
                    || c.StartsWith("chiseled") || c.StartsWith("glass") || c.StartsWith("chest") || c.StartsWith("crate"))
                    return "mine: structure or road above";
            }
            return null;
        }

        string MineHazard(BlockPos p, bool removing = false)
        {
            var ba = sapi.World.BlockAccessor;
            // Safety-only simulation of one removal. Never disclose buried resources.
            System.Func<BlockPos,Block> after = q => removing && q.Equals(p) ? sapi.World.GetBlock(0) : ba.GetBlock(q, BlockLayersAccess.Solid);
            SettleFalling(MidOf(p), 6);
            // Alive only: one settled just now is dead but still listed until the tick ends (road 607 section 39, 15.10:
            // every cut of the gravel hill stopped at its own settled slide, «terrain is already falling»).
            foreach (Entity e in sapi.World.GetEntitiesAround(MidOf(p), 5, 5, en => en is EntityBlockFalling && en.Alive))
                return "mine: terrain is already falling; wait away from the slope";
            for (int dx = -1; dx <= 1; dx++) for (int dz = -1; dz <= 1; dz++) for (int dy = -1; dy <= 2; dy++)
            {
                var q = p.AddCopy(dx, dy, dz);
                if (ba.GetChunkAtBlockPos(q) == null) return "mine: surroundings not loaded";
                if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0) return "mine: unsafe fluid boundary";
                Block b = after(q);
                if (b.Code.Path.StartsWith("rockcracked-")) return "mine: unstable rock boundary";
                var falling = b.GetBehavior<BlockBehaviorUnstableFalling>();
                if (falling == null) continue;
                // Full cubes are a conservative subset of the game's attachable supports; snow on a stone path or a slab is
                // held as the game holds it (IsAttached) unless it is the cell dug out from under it.
                bool under = removing && q.DownCopy().Equals(p);
                if (!FullCube(after(q.DownCopy())) && (under || !falling.IsAttached(ba, q))) return "mine: remove loose overhang from the top first";
                if (falling.fallSideways)
                    foreach (BlockFacing f in BlockFacing.HORIZONTALS)
                    {
                        var side = q.AddCopy(f);
                        if (ba.GetChunkAtBlockPos(side) == null || ba.GetChunkAtBlockPos(side.DownCopy()) == null)
                            return "mine: slope not loaded";
                        if (after(side).Replaceable >= 6000 && after(side.DownCopy()).Replaceable >= 6000)
                            return "mine: widen the upper bench first; sideways slide";
                    }
            }
            return null;
        }

        string MineBodyRisk()
        {
            var h = bot.WatchedAttributes.GetTreeAttribute("health");
            if (h != null && h.GetFloat("currenthealth") < h.GetFloat("maxhealth") * .8f) return "mine: wounded; retreat";
            if (bot.Swimming) return "mine: swimming; retreat";
            if (Hunger != null && Hunger.Saturation < Hunger.MaxSaturation * .3f) return "mine: hungry; retreat";
            // Monsters, wolves and temporal storms are no stop for the residents (15.10: «пока бы предпочёл, чтобы
            // нпс игнорировали опасности в плане монстров, волков и т. д.» — the road stood twice in a storm, Нарам waited it
            // out). The file claudebots/heed-monsters brings the retreat back.
            if (!FlagFiles.On("heed-monsters")) return null;
            var storms = sapi.ModLoader.GetModSystem<SystemTemporalStability>();
            if (storms != null && (storms.StormStrength > 0 || storms.GetTemporalStability(bot.ServerPos.XYZ) < .6f))
                return "mine: temporal danger; retreat";
            foreach (Entity e in sapi.World.GetEntitiesAround(bot.ServerPos.XYZ, 8, 5, en => en.Alive && en.EntityId != bot.EntityId))
            {
                string c = e.Code == null ? "" : e.Code.Path;
                if (!(c.StartsWith("drifter") || c.StartsWith("bowtorn") || c.StartsWith("shiver") || c.StartsWith("locust")
                    || c.StartsWith("bell-") || c.StartsWith("wolf") || c.StartsWith("bear") || c.StartsWith("hyena"))) continue;
                if (ClearLine(EyeAt(bot.ServerPos.XYZ), EyeAt(e.ServerPos.XYZ), e.ServerPos.AsBlockPos))
                    return "mine: a dangerous creature in sight; retreat";
            }
            return null;
        }

        int MineLight(BlockPos p) { return sapi.World.BlockAccessor.GetLightLevel(p, EnumLightLevelType.MaxTimeOfDayLight); }

        bool MineFootSafe(BlockPos p)
        {
            var ba = sapi.World.BlockAccessor;
            if (ba.GetChunkAtBlockPos(p) == null || !Standable(p) || !FullCube(ba.GetBlock(p.DownCopy(), BlockLayersAccess.Solid))) return false;
            for (int y = 0; y < 3; y++)
            {
                var q = p.AddCopy(0, y, 0);
                var b = ba.GetBlock(q, BlockLayersAccess.Solid);
                // Air and a torch are passable; never call an unknown partial block clear.
                if (b.Id != 0 && !b.Code.Path.StartsWith("torch-")) return false;
                if (ba.GetBlock(q, BlockLayersAccess.Fluid).Id != 0) return false;
            }
            return true;
        }

        IEnumerable<object> MineViewSkill(JObject o)
        {
            var ba = sapi.World.BlockAccessor;
            BlockPos origin = bot.ServerPos.AsBlockPos;
            var visible = new JArray();
            int r = Math.Max(1, Math.Min(6, (int?)o["r"] ?? 4));
            for (int dx = -r; dx <= r; dx++) for (int dy = -r; dy <= r; dy++) for (int dz = -r; dz <= r; dz++)
            {
                var p = origin.AddCopy(dx, dy, dz);
                if (ba.GetChunkAtBlockPos(p) == null) continue;
                var b = ba.GetBlock(p, BlockLayersAccess.Solid);
                if (b.Id == 0 || !Exposed(p) || !InSight(p)) continue;
                bool reach = CanHit(p);
                visible.Add(new JObject { ["pos"] = new JArray(p.X, p.Y, p.Z), ["code"] = b.Code.Path,
                    ["tier"] = b.RequiredMiningTier, ["reach"] = reach, ["natural"] = MineNatural(b),
                    ["cover"] = MineCover(b), ["breakRisk"] = reach && (MineNatural(b) || MineCover(b)) ? MineHazard(p,true) : null });
            }
            var steps = new JArray();
            foreach (var f in BlockFacing.HORIZONTALS) for (int y = -1; y <= 1; y++)
            {
                var p = origin.AddCopy(f).Add(0, y, 0);
                if (MineFootSafe(p)) steps.Add(new JArray(p.X, p.Y, p.Z));
            }
            var clear = new JArray();
            if (o["inspect"] != null)
            {
                BlockPos p = MinePos(o["inspect"]);
                // One already planned cell. Missing from visible blocks does not mean air.
                if (EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(p)) <= r + 1 && ba.GetChunkAtBlockPos(p) != null
                    && ba.GetBlock(p, BlockLayersAccess.Solid).Id == 0 && ba.GetBlock(p, BlockLayersAccess.Fluid).Id == 0
                    && ClearLine(EyeAt(bot.ServerPos.XYZ), MidOf(p), p)) clear.Add(new JArray(p.X,p.Y,p.Z));
            }
            job.Status = "mineview " + new JObject { ["pos"] = Arr(bot.ServerPos.XYZ), ["cells"] = visible,
                ["steps"] = steps, ["clear"] = clear, ["inspected"] = o["inspect"], ["light"] = MineLight(origin.UpCopy()), ["risk"] = MineBodyRisk(),
                ["backfill"] = CountCarried(MineBackfill), ["atHours"] = sapi.World.Calendar.TotalHours }.ToString(Formatting.None);
            yield break;
        }

        IEnumerable<object> MineStepSkill(JObject o)
        {
            BlockPos p = MinePos(o["pos"]);
            var ba = sapi.World.BlockAccessor;
            if ((bool?)o["restore"] == true)
            {
                string restoreWhy = MineProtected(p);
                if (restoreWhy != null) throw new TaskFail(restoreWhy);
                if (EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(p)) > PlaceReach-.5)
                    throw new TaskFail("mine: restore from the safe edge within reach");
                Block current = ba.GetBlock(p);
                if (!MineCover(current))
                {
                    if (current.Id != 0) throw new TaskFail("mine: restore cell changed; never replace it");
                    string wanted = (string)o["what"] ?? "soil";
                    bool bridge = wanted.StartsWith("gravel-") && !FullCube(ba.GetBlock(p.DownCopy(),BlockLayersAccess.Solid));
                    System.Func<ItemStack,bool> fillMatch = st => bridge ? MineBackfill(st) :
                        st.Collectible is Block && MineCover((Block)st.Collectible) &&
                        (wanted == "soil" ? st.Collectible.Code.Path.StartsWith("soil-") : st.Collectible.Code.Path == wanted);
                    if (!Equip(fillMatch)) throw new TaskFail(bridge ? "mine: need firm soil to bridge the probe hole under gravel" : "mine: keep the excavated material for restoration");
                    string material = bot.RightHandItemSlot.Itemstack.Collectible.Code.Path;
                    foreach (object s in PlaceSkill(new JObject { ["what"]=material,
                        ["cells"]=new JArray((object)new JArray(p.X,p.Y,p.Z)), ["replace"]=false })) yield return s;
                    if (!MineCover(ba.GetBlock(p))) throw new TaskFail("mine: restoration not completed");
                }
                job.Status = "minestep restored " + P(p);
                yield break;
            }
            if ((bool?)o["walk"] == true)
            {
                BlockPos at = bot.ServerPos.AsBlockPos;
                if (Math.Abs(p.X-at.X) + Math.Abs(p.Z-at.Z) > 1 || Math.Abs(p.Y-at.Y) > 1)
                    throw new TaskFail("mine: only one adjacent step");
                if (!MineFootSafe(p)) throw new TaskFail("mine: no checked floor and headroom");
                if (MineHazard(p) != null) throw new TaskFail(MineHazard(p));
                foreach (object s in WalkTo(new Vec3d(p.X + .5, p.Y, p.Z + .5), .15, 12)) yield return s;
                if (!MineFootSafe(p) || Math.Abs(bot.ServerPos.X - p.X - .5) > .4 || Math.Abs(bot.ServerPos.Z - p.Z - .5) > .4)
                    throw new TaskFail("mine: step not reached");
                job.Status = "minestep walked " + P(p);
                yield break;
            }
            // No automatic approach or chest fetching: choose a carried tool before DigBlock.
            string protectedWhy = MineProtected(p);
            if (protectedWhy != null) throw new TaskFail(protectedWhy);
            if (ba.GetBlock(p).Id == 0) { job.Status = "minestep already clear " + P(p); yield break; }
            if (!CanHit(p)) throw new TaskFail("mine: target not visible within reach");
            var block = ba.GetBlock(p);
            bool cover = (bool?)o["cover"] == true;
            bool tidy = (bool?)o["tidy"] == true;
            if (tidy && !MineClutter(block)) throw new TaskFail("mine: tidy only loose sticks, ferns and wild grass");
            if (cover && block.Code.Path.StartsWith("gravel-") && CountCarried(MineBackfill) < 1)
                throw new TaskFail("mine: carry firm soil for restoring a gravel probe before excavation");
            string toolPrefix = cover ? "shovel-" : "pickaxe-";
            int need = block.RequiredMiningTier;
            bool byHand = false;
            if (!tidy && !Equip(st => st.Collectible.Code.Path.StartsWith(toolPrefix) && st.Collectible.ToolTier >= need
                && st.Collectible.GetRemainingDurability(st) > 2))
            {
                // Soil, forest floor and gravel come off by hand when there is no shovel, slower, as a player digs them
                // (19.10: «прокопать лопатой или руками мягкие блоки»; Нарам had no shovel, so no probe pit was
                // ever dug and every place without bare rock was given up). The pick goes to the bag; rock still wants one.
                if (!cover || need > 0) throw new TaskFail("mine: need a carried " + toolPrefix + " with spare durability");
                Unequip();
                if (!bot.RightHandItemSlot.Empty) throw new TaskFail("mine: no room in the bag to free a hand for digging");
                byHand = true;
            }
            System.Func<string> guard = () =>
            {
                if (!CanHit(p)) return "mine: lost sight or reach";
                if (tidy ? !MineClutter(ba.GetBlock(p)) : cover ? !MineCover(ba.GetBlock(p)) : !MineNatural(ba.GetBlock(p)))
                    return cover ? "mine: only soil, forest floor and full gravel as cover" : "mine: only natural rock and ore";
                BlockPos at = bot.ServerPos.AsBlockPos;
                if (p.X == at.X && p.Z == at.Z && p.Y < at.Y) return "mine: never dig below own feet";
                if (cover && p.Y < at.Y-1) return "mine: uncover only one step below the standing place";
                if (cover && (!FullCube(ba.GetBlock(p.DownCopy(), BlockLayersAccess.Solid)) || MineHazard(p.DownCopy()) != null))
                    return "mine: cover has no safe solid floor; keep the return stair";
                int free = 0;
                for (int i = 0; bag != null && i < bag.Count; i++) if (bag[i].Empty) free++;
                if (free < 2) return "mine: reserve two free slots for every drop";
                return MineBodyRisk() ?? MineProtected(p) ?? MineHazard(p,true);
            };
            HoldTorch();        // in the dark a lit torch in hand, not a torch set (18.10: «может держать факел в руках»)
            string why = guard();
            if (why != null) throw new TaskFail(why);
            var center = MidOf(p);
            var before = LyingAround(center, 6);
            var original = new HashSet<long>(before);
            string[] outcome = new string[2];
            foreach (object s in DigBlock(p, outcome, guard)) yield return s;
            if (outcome[0] != null || outcome[1] != null) throw new TaskFail(outcome[1] ?? outcome[0]);
            foreach (object s in SweepUp(before, center, 6, outcome)) yield return s;
            foreach (EntityItem item in GroundItems(center, 6, Matcher("all")))
                if (!original.Contains(item.EntityId)) throw new TaskFail("mine: uncollected drops; recover them before more digging");
            if (outcome[1] != null) throw new TaskFail(outcome[1]);
            job.Status = "minestep " + (tidy ? "tidied " : cover ? "cleared " : "mined ") + P(p) + (byHand ? " by hand" : "") + "; " + CarriedText();
        }
    }
}
