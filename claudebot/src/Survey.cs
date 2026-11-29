using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// survey: what there is around a place to build with, as one sees it walking about: trees by wood, bare rock and
    /// rock just under the soil by kind, loose stones and flint on the ground, clay, sand, gravel and peat near the
    /// surface, reeds and tall grass (thatch), water; wild food (berry bushes, mushrooms, wild crops) and where the nearest
    /// of each is. The bot goes there and looks around first; the answer is what a village's style and a house's
    /// materials can be made of, and where to go for what.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        IEnumerable<object> SurveySkill(JObject o)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Vec3d at = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ.Clone();
            int r = Math.Max(8, Math.Min(48, (int?)o["r"] ?? 32));
            if (HorizDist(bot.ServerPos.XYZ, at) > 8)
            {
                Progress("going to look around " + P(at));
                foreach (object s in WalkTo(at, 4)) yield return s;
            }
            int cx = (int)Math.Floor(at.X), cz = (int)Math.Floor(at.Z);
            for (int i = 0; i < 40 && LoadArea(cx - r, cz - r, cx + r, cz + r) > 0; i++) yield return 0.25;
            if (LoadArea(cx - r, cz - r, cx + r, cz + r) > 0)
                throw new TaskFail("survey area is not loaded yet; no geological result recorded");
            Emote("lookaround", 3);
            yield return 3.0;

            var trees = new Dictionary<string, int>();
            var bare = new Dictionary<string, int>();
            var under = new Dictionary<string, int>();
            var loose = new Dictionary<string, int>();
            var clay = new Dictionary<string, int>();
            var sand = new Dictionary<string, int>();
            var gravel = new Dictionary<string, int>();
            int flint = 0, peat = 0, reeds = 0, grass = 0, water = 0, saltWater = 0, soil = 0, columns = 0, bushes = 0, mushrooms = 0, crops = 0, fruit = 0;
            // The nearest of each kind of find (to the middle of the look): its place.
            var nearName = new List<string>();
            var nearPos = new List<BlockPos>();
            var nearD = new List<double>();
            System.Action<string, int, int, int> near = (name, nx, ny, nz) =>
            {
                double d = Sq(nx - cx) + Sq(nz - cz);
                int i = nearName.IndexOf(name);
                if (i < 0) { nearName.Add(name); nearPos.Add(new BlockPos(nx, ny, nz, 0)); nearD.Add(d); }
                else if (d < nearD[i]) { nearPos[i] = new BlockPos(nx, ny, nz, 0); nearD[i] = d; }
            };
            var pos = new BlockPos(0, 0, 0, 0);
            for (int x = cx - r; x <= cx + r; x++)
            {
                for (int z = cz - r; z <= cz + r; z++)
                {
                    if (Sq(x - cx) + Sq(z - cz) > r * r) continue;
                    columns++;
                    int top = ba.GetRainMapHeightAt(x, z);
                    string treeWood = null;
                    int groundY = -1;
                    bool fruitHere = false;
                    for (int y = top + 2; y > Math.Max(1, top - 40); y--)
                    {
                        pos.Set(x, y, z);
                        Block solid = ba.GetBlock(pos, BlockLayersAccess.Solid);
                        if (solid == null || solid.Id == 0)
                        {
                            Block fluid = ba.GetBlock(pos, BlockLayersAccess.Fluid);
                            if (fluid != null && fluid.Id != 0 && fluid.BlockMaterial != EnumBlockMaterial.Lava)
                            {
                                // The sea apart: salt water is fished but no bowl is rinsed nor a bucket filled in it
                                // (24.11 «Проба» e286: Ульяна's «water» finds on the board were the sea, and her rinse
                                // there failed «no fresh water» again and again).
                                if (fluid.LiquidCode == "saltwater") { saltWater++; near("salt water (sea)", x, y, z); }
                                else { water++; near("water", x, y, z); }
                                break;
                            }
                            continue;
                        }
                        string path = solid.Code == null ? "" : solid.Code.Path;
                        if (path.StartsWith("fruittree-"))
                        {
                            // A fruit tree (apples, cherries, pears…): its fruit is picked by hand when ripe (forage what=fruit).
                            if (!fruitHere) { fruitHere = true; fruit++; near("fruit trees", x, y, z); }
                            continue;
                        }
                        if (solid.BlockMaterial == EnumBlockMaterial.Leaves) continue;
                        if (IsTreeLog(solid))
                        {
                            if (treeWood == null)
                            {
                                treeWood = solid.FirstCodePart(2) ?? "?";
                                near("trees " + treeWood, x, y, z);
                            }
                            continue;
                        }
                        if (path.StartsWith("loosestones-")) { Inc(loose, solid.FirstCodePart(1)); near("stones", x, y, z); continue; }
                        if (path.StartsWith("looseflints-")) { flint++; near("flint", x, y, z); continue; }
                        if (path.StartsWith("loose")) continue;
                        if (path.StartsWith("tallplant-")) { reeds++; near(path.StartsWith("tallplant-coopersreed") ? "cattails" : "reeds", x, y, z); continue; }
                        if (path.StartsWith("fruitingbush-")) { bushes++; near("berry bushes", x, y, z); continue; }
                        if (path.StartsWith("mushroom-")) { mushrooms++; near("mushrooms", x, y, z); continue; }
                        if (path.StartsWith("crop-")) { crops++; near("wild crops", x, y, z); continue; }
                        if (solid.BlockMaterial == EnumBlockMaterial.Plant || path.StartsWith("tallgrass") || path.StartsWith("snowlayer"))
                        {
                            if (path.StartsWith("tallgrass")) grass++;
                            continue;
                        }
                        groundY = y;
                        break;
                    }
                    if (treeWood != null) Inc(trees, treeWood);
                    if (groundY < 0) continue;
                    // The ground itself and what lies 1-3 blocks under it (a few spade cuts down).
                    bool naturalCover = true;
                    for (int d = 0; d <= 3; d++)
                    {
                        pos.Set(x, groundY - d, z);
                        Block b = ba.GetBlock(pos, BlockLayersAccess.Solid);
                        string p = b == null || b.Code == null ? "" : b.Code.Path;
                        if (p.StartsWith("rock-"))
                        {
                            Inc(d == 0 ? bare : under, b.FirstCodePart(1));
                            if (d == 0 || naturalCover)
                                near((d == 0 ? "rock " : "buried rock ") + b.FirstCodePart(1), x, groundY - d, z);
                            break;                  // under rock: more rock
                        }
                        if (!(p.StartsWith("soil-") || p.StartsWith("forestfloor-") || p.StartsWith("sand-")
                            || p.StartsWith("gravel-") || p.StartsWith("rawclay-") || p.StartsWith("peat"))) naturalCover = false;
                        if (p.StartsWith("rawclay-")) { Inc(clay, b.FirstCodePart(1)); near("clay", x, groundY - d, z); continue; }
                        if (p.StartsWith("sand-")) { Inc(sand, b.FirstCodePart(1)); continue; }
                        if (p.StartsWith("gravel-")) { Inc(gravel, b.FirstCodePart(1)); continue; }
                        if (p.StartsWith("peat")) { peat++; continue; }
                        if (d == 0 && (p.StartsWith("soil") || p.StartsWith("forestfloor"))) soil++;
                    }
                }
            }
            var sb = new StringBuilder();
            sb.Append("around ").Append(cx).Append(' ').Append(cz).Append(" (r ").Append(r).Append(", ").Append(columns).Append(" columns): ");
            sb.Append("trees (trunks): ").Append(Top(trees));
            sb.Append("; bare rock (cliffs, outcrops): ").Append(Top(bare));
            sb.Append("; rock 1-3 blocks under the soil: ").Append(Top(under));
            sb.Append("; loose stones on the ground: ").Append(Top(loose));
            sb.Append("; flint on the ground: ").Append(flint);
            sb.Append("; clay near the surface: ").Append(Top(clay));
            sb.Append("; sand: ").Append(Top(sand));
            sb.Append("; gravel: ").Append(Top(gravel));
            sb.Append("; peat: ").Append(peat);
            sb.Append("; reeds (cattail, papyrus, tule): ").Append(reeds);
            sb.Append("; tall grass (dry grass, thatch): ").Append(grass);
            sb.Append("; soil: ").Append(soil);
            sb.Append("; water: ").Append(water).Append(" columns");
            if (saltWater > 0) sb.Append("; salt water (sea): ").Append(saltWater).Append(" columns");
            sb.Append("; berry bushes: ").Append(bushes);
            sb.Append("; fruit trees: ").Append(fruit).Append(" columns");
            sb.Append("; mushrooms: ").Append(mushrooms);
            sb.Append("; wild crops: ").Append(crops);
            if (nearName.Count > 0)
            {
                var parts = new List<string>();
                // Rock far below where I stand is said so (e473, 23.10 22:20 live: «rock shale 511828 108 511719» at the
                // bottom of a hollow 8 under Горазд, and the pick sent to it twice from the rim).
                int feet = (int)Math.Floor(bot.ServerPos.Y + 0.01);
                for (int i = 0; i < nearName.Count; i++)
                {
                    bool rock = nearName[i].StartsWith("rock ") || nearName[i].StartsWith("buried rock ");
                    int below = feet - nearPos[i].Y;
                    bool here = rock && HorizDist(bot.ServerPos.XYZ, at) <= 8;
                    parts.Add(nearName[i] + " " + P(nearPos[i]) + (here && below > 2 ? " (" + below + " below my feet)"
                        : here && below < -3 ? " (" + (-below) + " above my feet)" : ""));
                }
                sb.Append("; nearest: ").Append(string.Join(", ", parts.ToArray()));
            }
            job.Status = sb.ToString();
        }

        static void Inc(Dictionary<string, int> d, string k)
        {
            if (k == null) return;
            int n;
            d.TryGetValue(k, out n);
            d[k] = n + 1;
        }

        static string Top(Dictionary<string, int> d)
        {
            if (d.Count == 0) return "none";
            var l = new List<KeyValuePair<string, int>>(d);
            l.Sort((a, b) => b.Value.CompareTo(a.Value));
            var parts = new List<string>();
            foreach (KeyValuePair<string, int> kv in l)
            {
                if (parts.Count >= 6) break;
                parts.Add(kv.Key + " " + kv.Value);
            }
            return string.Join(", ", parts.ToArray());
        }
    }
}
