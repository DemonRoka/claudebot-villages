using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Support beams (1.22), placed as a player places them: a beam runs from a point to a point (at most 20 blocks), its
    /// holder block sits in the cell of its start (a free cell, or one that holds beams already), and it takes as many
    /// beam items as its length rounded up. The player's way (two clicks, a client-side preview) needs a player; the bot
    /// calls the holder's AddBeam itself, as the game's ModSystemSupportBeamPlacer does once the second click lands.
    /// A plain SetBlock of a beam block would leave an empty, invisible holder.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        /// <summary>
        /// Order "beam": from=x,y,z to=x,y,z [wood=oak | what=supportbeam-oak], or beams=[[x1,y1,z1,x2,y2,z2(,"code")],...],
        /// or plan=name (its "beams"). Points are block coordinates with fractions: a beam along the top of a wall at y 118
        /// from x 511800 to 511806 is from=511800,118,511760.5 to=511806,118,511760.5.
        /// </summary>
        IEnumerable<object> BeamSkill(JObject o)
        {
            string defWhat = (string)o["what"] ?? "supportbeam-" + ((string)o["wood"] ?? "oak");
            var list = new List<double[]>();
            var codes = new List<string>();
            JArray arr = o["beams"] as JArray;
            if (o["plan"] != null)
            {
                JObject saved = LoadPlan((string)o["plan"]);
                arr = saved["beams"] as JArray;
                if (arr == null || arr.Count == 0) throw new TaskFail("the plan " + (string)o["plan"] + " has no beams");
            }
            if (arr != null)
            {
                foreach (JToken t in arr)
                {
                    var c = t as JArray;
                    if (c == null || c.Count < 6) throw new TaskFail("beams=[[x1,y1,z1,x2,y2,z2],...] (a 7th item: the beam's code)");
                    list.Add(new[] { (double)c[0], (double)c[1], (double)c[2], (double)c[3], (double)c[4], (double)c[5] });
                    codes.Add(c.Count > 6 ? (string)c[6] : defWhat);
                }
            }
            else
            {
                double[] a = PointArg(o["from"], "from"), b = PointArg(o["to"], "to");
                list.Add(new[] { a[0], a[1], a[2], b[0], b[1], b[2] });
                codes.Add(defWhat);
            }
            string forPlayer = ForPlayer(o);
            int placed = 0, used = 0;
            var skipped = new List<string>();
            for (int i = 0; i < list.Count; i++)
            {
                double[] q = list[i];
                var res = new string[2];
                foreach (object s in PlaceBeam(new Vec3d(q[0], q[1], q[2]), new Vec3d(q[3], q[4], q[5]), codes[i], forPlayer, res)) yield return s;
                if (res[1] != null)
                {
                    if (list.Count == 1) throw new TaskFail(res[1]);
                    skipped.Add(res[1]);
                    if (res[1].StartsWith("I ran out")) break;
                    continue;
                }
                placed++;
                used += int.Parse(res[0]);
            }
            job.Status = placed + " beam(s) placed, " + used + " beam items used" + (skipped.Count > 0 ? "; not placed: " + string.Join("; ", skipped) : "");
            if (placed == 0) throw new TaskFail(job.Status);
        }

        static double[] PointArg(JToken t, string name)
        {
            var a = t as JArray;
            if (a == null && t != null && t.Type == JTokenType.String)
            {
                string[] f = ((string)t).Split(',');
                if (f.Length == 3) a = new JArray(double.Parse(f[0], System.Globalization.CultureInfo.InvariantCulture),
                    double.Parse(f[1], System.Globalization.CultureInfo.InvariantCulture), double.Parse(f[2], System.Globalization.CultureInfo.InvariantCulture));
            }
            if (a == null || a.Count != 3) throw new TaskFail(name + "=x,y,z (block coordinates, fractions allowed)");
            return new[] { (double)a[0], (double)a[1], (double)a[2] };
        }

        /// <summary>One beam; res[0] the beam items it took, res[1] why it was not placed.</summary>
        IEnumerable<object> PlaceBeam(Vec3d a, Vec3d b, string what, string forPlayer, string[] res)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block beamBlock = sapi.World.GetBlock(new AssetLocation(what.Contains(":") ? what : "game:" + what));
            if (beamBlock == null || !(beamBlock is BlockSupportBeam))
            {
                res[1] = "no such beam: " + what + " (supportbeam-oak, supportbeam-pine, ...)";
                yield break;
            }
            double len = a.DistanceTo(b);
            if (len < 0.05 || len > 20)
            {
                res[1] = "a beam is 0.05 to 20 blocks long, this one " + N(len);
                yield break;
            }
            int need = (int)Math.Ceiling(len);
            var cell = new BlockPos((int)Math.Floor(a.X), (int)Math.Floor(a.Y), (int)Math.Floor(a.Z), 0);
            var endCell = new BlockPos((int)Math.Floor(b.X), (int)Math.Floor(b.Y), (int)Math.Floor(b.Z), 0);
            string why = WorkBlocked(cell, forPlayer) ?? WorkBlocked(endCell, forPlayer);
            if (why != null)
            {
                res[1] = why;
                yield break;
            }
            BEBehaviorSupportBeam holder = ba.GetBlockEntity(cell)?.GetBehavior<BEBehaviorSupportBeam>();
            Block cur = ba.GetBlock(cell);
            if (holder == null && cur.Id != 0 && cur.Replaceable < 6000)
            {
                res[1] = "a beam starts in a free cell (or one with beams): " + P(cell) + " is " + cur.Code.ToShortString();
                yield break;
            }
            // The beams themselves: the same wood as asked for (from the bag, the ground or the chests near).
            System.Func<ItemStack, bool> match = st => st != null && st.Collectible == beamBlock;
            int have = CountCarried(match);
            if (have < need)
            {
                var got = new int[1];
                Progress("fetching " + what);
                foreach (object s in GatherSome(match, need - have, got)) yield return s;
                have = CountCarried(match);
                if (have < need)
                {
                    res[1] = "I ran out of " + what + ": a beam " + N(len) + " long takes " + need + ", I have " + have;
                    yield break;
                }
            }
            // Up to its start, as one reaches to place it.
            Vec3d at = a.Clone();
            if (bot.ServerPos.XYZ.DistanceTo(at) > 4.5)
            {
                var stand = new Vec3d(at.X, at.Y, at.Z);
                IEnumerator<object> walk = WalkTo(stand, 3.5, 30).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;              // a beam under the eaves: from as near as the bot got
                    }
                    yield return walk.Current;
                }
            }
            if (bot.ServerPos.XYZ.DistanceTo(at) > 7)
            {
                res[1] = "could not get near the beam's start at " + P(at);
                yield break;
            }
            Equip(match);
            FaceTowards(at);
            PlayAnim("interactstatic");
            yield return 0.4;
            StopAnim("interactstatic");
            holder = ba.GetBlockEntity(cell)?.GetBehavior<BEBehaviorSupportBeam>();
            if (holder == null)
            {
                cur = ba.GetBlock(cell);
                if (cur.Id != 0 && cur.Replaceable < 6000)
                {
                    res[1] = P(cell) + " is no longer free";
                    yield break;
                }
                ba.SetBlock(beamBlock.BlockId, cell);
                holder = ba.GetBlockEntity(cell)?.GetBehavior<BEBehaviorSupportBeam>();
                if (holder == null)
                {
                    res[1] = "the beam's holder did not take at " + P(cell);
                    yield break;
                }
            }
            holder.AddBeam(new Vec3f((float)(a.X - cell.X), (float)(a.Y - cell.Y), (float)(a.Z - cell.Z)),
                new Vec3f((float)(b.X - cell.X), (float)(b.Y - cell.Y), (float)(b.Z - cell.Z)), BlockFacing.UP, beamBlock);
            ba.GetBlockEntity(cell).MarkDirty(true);
            int taken = 0;
            while (taken < need)
            {
                ItemStack st = TakeOut(match, need - taken);
                if (st == null) break;
                taken += st.StackSize;
            }
            sapi.World.PlaySoundAt(new AssetLocation("game:sounds/block/planks"), at.X, at.Y, at.Z, null, true, 16, 0.8f);
            res[0] = taken.ToString();
            Progress("beam " + P(a) + " -> " + P(b) + ", " + taken + " " + what);
            yield return 0.3;
        }
    }
}
