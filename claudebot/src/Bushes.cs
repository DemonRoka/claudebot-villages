using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Berry bushes as a player knows them (19.10: «разберем механику ягодных кустов… уход, сбор урожая,
    /// черенки с самых лучших по параметрам, поиск таких по миру»; stage 1 — looking at them, a memory of them, picking
    /// into the bag).
    ///
    /// 1.22 fruiting bushes, fruitingbush-{wild|grown}-{type}-{cover} (BEBehaviorFruitingBush): young → mature →
    /// flowering → ripening → ripe → mature again (dormant in the cold). A player sees a bush and its kind from afar
    /// (BushSeeR), its flowers and berries some way off (BushStageR), and what the block's info tells — wild or planted,
    /// health, traits, the days left, when a cutting can be taken, the soil's N P K under a planted one — only looking at
    /// it close (SeeClose, as `see` reads the objects). So does the bot:
    ///   bush look [r=48] [type=blueberry,…] [n=40] [close=N] [skip=[[x,y,z]…]] [known=[[x,y,z]…]]
    ///     from where it stands; close=N walks up to N of the nearest not read yet (not in skip) and reads them; known:
    ///     remembered places — one in sight with no bush now is told gone;
    ///   bush pick [r=24] [x= z= | pos=] [type=] [n=12]: the ripe ones in sight, nearest first, into the bag as a
    ///     player's hand takes them (the game's own yield: health × traits);
    ///   bush debug pos= [stage=ripe|…] [traits=a,b] [health=…] [cut=months ago] [days=]: test servers only.
    /// The answer's text is for the agent; the end event carries "bushes": {at, rows, gone} for the memory (bushes.py).
    ///
    /// Stage 2 (19.10 «Инженер 2»: «доделывай»): the cuttings and the care of planted bushes, as a player does.
    ///   bush cut [cells=[[x,y,z]…] | pos=] [type=] [r=24] [n=1]: a cutting with a knife, shift + right click held for the
    ///     bush's cuttingTime (the knife's speed), once a year a bush; it carries the bush's traits (the game's SetHarvested);
    ///   bush plant [type=] [cells=[[x,z]|[x,y,z]…] | x= z= | pos=] [r=4] [gap=2] [n=]: cuttings from the bag onto soil (the
    ///     game takes a cutting only on a block with fertility); it grows into a planted bush in 2–4 months;
    ///   bush feed [what=compost|bonemeal|saltpeter|potash] [cells= | pos=] [r=16] [n=1]: fertilizer onto the soil of the
    ///     planted bushes in sight, poorest first (a planted bush's health is its soil's N P K: under 10 barren, under 30
    ///     struggling, under 80 healthy, else bountiful);
    ///   bush look … [x= z= | pos=]: walks there first; planted cuttings are told too (days to grow, their traits close).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const int BushSeeR = 64, BushStageR = 24;
        static readonly string[] BushStages = { "young", "mature", "flowering", "ripening", "ripe", "dormant" };
        static readonly string[] BushHealth = { "barren", "struggling", "healthy", "bountiful" };
        static MethodInfo bushSetState;

        /// <summary>The rows of the bush order now running, for its end event (FinishJob → BushEvent).</summary>
        JObject bushReport;
        string bushReportJob;

        void BushEvent(JObject ev, string jobId)
        {
            if (bushReport == null || bushReportJob != jobId) return;
            ev["bushes"] = bushReport;
            bushReport = null;
            bushReportJob = null;
        }

        static bool IsBush(Block b) => b != null && b.Code != null && b.Code.Path.StartsWith("fruitingbush-");
        static bool IsBushCutting(Block b) => b != null && b.Code != null && b.Code.Path.StartsWith("fruitingbushcutting-");
        static bool IsBushCuttingStack(ItemStack st, string[] types) => st != null && st.Block != null && IsBushCutting(st.Block) && BushOfTypes(st.Block, types);
        static FieldInfo cuttingTraitsF;

        BEBehaviorFruitingBush BushAt(BlockPos p)
        {
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(p);
            return be == null ? null : be.GetBehavior<BEBehaviorFruitingBush>();
        }

        BEBehaviorFruitingBushCutting BushCuttingAt(BlockPos p)
        {
            BlockEntity be = sapi.World.BlockAccessor.GetBlockEntity(p);
            return be == null ? null : be.GetBehavior<BEBehaviorFruitingBushCutting>();
        }

        /// <summary>The traits a planted cutting carries (the game keeps them to itself until it grows).</summary>
        static string[] CuttingTraits(BEBehaviorFruitingBushCutting c)
        {
            if (cuttingTraitsF == null) cuttingTraitsF = typeof(BEBehaviorFruitingBushCutting).GetField("traits", BindingFlags.NonPublic | BindingFlags.Instance);
            string t = cuttingTraitsF == null || c == null ? null : cuttingTraitsF.GetValue(c) as string;
            return t == null ? new string[0] : t.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
        }

        static string StackTraits(ItemStack st)
        {
            string t = st == null ? null : st.Attributes.GetString("traits", null);
            return string.IsNullOrEmpty(t) ? "no traits" : t.Replace(",", " ");
        }

        /// <summary>A planted cutting's row: its kind from afar; within BushStageR the days till it is a bush; close, its traits.</summary>
        JObject CuttingRow(BlockPos p, Block b, double d)
        {
            var row = new JObject { ["pos"] = new JArray(p.X, p.Y, p.Z), ["type"] = b.Variant["type"], ["d"] = Math.Round(d, 1), ["cutting"] = true };
            BEBehaviorFruitingBushCutting c = BushCuttingAt(p);
            if (d > BushStageR || c == null) return row;
            row["days"] = Math.Round(Math.Max(0, c.matureTotalDays - sapi.World.Calendar.TotalDays), 1);
            if (d > SeeClose) return row;
            row["close"] = true;
            row["traits"] = new JArray(CuttingTraits(c));
            return row;
        }

        static string[] BushTypes(JToken t)
        {
            string[] pats = Pats(t);
            return pats == null || pats.Length == 0 ? null : pats;
        }

        static bool BushOfTypes(Block b, string[] types)
        {
            if (types == null) return true;
            string type = b.Variant["type"];
            foreach (string t in types) if (t == type) return true;
            return false;
        }

        /// <summary>
        /// A bush's row as the bot sees it from `d` metres (from the eye): its kind always; within BushStageR what grows on
        /// it; within SeeClose the block's info, as a player reads it looking at the bush.
        /// </summary>
        JObject BushRow(BlockPos p, Block b, BEBehaviorFruitingBush fb, double d)
        {
            var row = new JObject { ["pos"] = new JArray(p.X, p.Y, p.Z), ["type"] = b.Variant["type"], ["d"] = Math.Round(d, 1) };
            if (d > BushStageR || fb == null || fb.BState == null) return row;
            FruitingBushState st = fb.BState;
            row["stage"] = BushStages[(int)st.Growthstate];
            if (d > SeeClose) return row;
            IGameCalendar cal = sapi.World.Calendar;
            row["close"] = true;
            row["wild"] = b.Variant["state"] == "wild";
            row["health"] = BushHealth[(int)fb.GetHealthState()];
            row["traits"] = new JArray(st.Traits ?? new string[0]);
            if (st.Growthstate != EnumFruitingBushGrowthState.Dormant)
            {
                double days = st.Growthstate == EnumFruitingBushGrowthState.Young ? st.MatureTotalDays - cal.TotalDays
                    : st.TransitionHoursLeft / cal.HoursPerDay;
                row["days"] = Math.Round(Math.Max(0, days), 1);
            }
            // A cutting once a year a bush (the game's yearsBetweenCuttings), in months as its info tells it.
            double years = (cal.TotalDays - st.LastCuttingTakenTotalDays) / cal.DaysPerYear;
            row["cutIn"] = years >= 1 ? 0 : (int)Math.Ceiling((1 - years) * 12);
            var soil = sapi.World.BlockAccessor.GetBlockEntity(p.DownCopy()) as BlockEntitySoilNutrition;
            if (soil != null && soil.Nutrients != null)
                row["npk"] = new JArray((int)Math.Round(soil.Nutrients[0]), (int)Math.Round(soil.Nutrients[1]), (int)Math.Round(soil.Nutrients[2]));
            return row;
        }

        /// <summary>What the row tells, in words (no brackets: it goes inside the line's).</summary>
        static string BushRest(JObject row)
        {
            if (row["cutting"] != null)
            {
                double? cd = (double?)row["days"];
                string s = "a planted cutting" + (cd == null ? "" : ", a bush in about " + N(cd.Value) + " days");
                if (row["close"] == null) return s;
                var ct = row["traits"] as JArray;
                return s + ", " + (ct == null || ct.Count == 0 ? "no traits" : "traits " + string.Join(" ", ct.ToObject<string[]>()));
            }
            var parts = new List<string>();
            string stage = (string)row["stage"];
            double? days = (double?)row["days"];
            string left = days == null ? "" : " " + N(days.Value) + " days";
            switch (stage)
            {
                case null: parts.Add("too far to tell its berries"); break;
                case "ripe": parts.Add("ripe berries" + (days == null ? "" : ", fresh about" + left + " more")); break;
                case "ripening": parts.Add("berries ripening" + (days == null ? "" : ", ripe in about" + left)); break;
                case "flowering": parts.Add("in flower" + (days == null ? "" : ", berries set in about" + left)); break;
                case "young": parts.Add("young bush" + (days == null ? "" : ", bears in about" + left)); break;
                case "dormant": parts.Add("dormant, bare for the cold"); break;
                default: parts.Add("no flowers or berries" + (days == null ? "" : ", flowers in about" + left)); break;
            }
            if (row["close"] == null) return string.Join(", ", parts);
            parts.Add((bool)row["wild"] ? "wild" : "planted");
            parts.Add("health " + (string)row["health"]);
            var traits = row["traits"] as JArray;
            parts.Add(traits == null || traits.Count == 0 ? "no traits" : "traits " + string.Join(" ", traits.ToObject<string[]>()));
            int cut = (int?)row["cutIn"] ?? 0;
            parts.Add(cut == 0 ? "a cutting can be taken now" : "a cutting in " + cut + " month" + (cut == 1 ? "" : "s"));
            if (row["npk"] is JArray npk) parts.Add("soil N" + npk[0] + " P" + npk[1] + " K" + npk[2]);
            return string.Join(", ", parts);
        }

        /// <summary>For `see`: what a bush seen from d metres (eye to its middle) shows — "" for any other block.</summary>
        string BushSeenText(BlockPos p, Block b, double d)
        {
            if (!IsBush(b)) return "";
            try
            {
                return BushRest(BushRow(p, b, BushAt(p), d));
            }
            catch (Exception)
            {
                return "";
            }
        }

        /// <summary>The bushes in sight from where the bot stands now (block entities of the chunks round it), within r of
        /// its eye, of the types asked: nearest first.</summary>
        List<BlockPos> BushesInSight(Sight s, int r, string[] types, bool cuttings = false)
        {
            var found = new List<KeyValuePair<double, BlockPos>>();
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int cs = GlobalConstants.ChunkSize;
            int bx = (int)Math.Floor(s.Eye.X), by = (int)Math.Floor(s.Eye.Y), bz = (int)Math.Floor(s.Eye.Z);
            if (chunkEntitiesProp == null) chunkEntitiesProp = typeof(IWorldChunk).GetProperty("BlockEntities");
            for (int cx = FloorDiv(bx - r, cs); cx <= FloorDiv(bx + r, cs); cx++)
            {
                for (int cz = FloorDiv(bz - r, cs); cz <= FloorDiv(bz + r, cs); cz++)
                {
                    if (sapi.WorldManager.GetMapChunk(cx, cz) == null) { s.Unloaded++; continue; }
                    for (int cy = Math.Max(0, (by - SeeBand) / cs); cy <= (by + SeeBand) / cs; cy++)
                    {
                        IWorldChunk ch = ba.GetChunk(cx, cy, cz);
                        var all = ch == null || chunkEntitiesProp == null ? null : chunkEntitiesProp.GetValue(ch) as System.Collections.IDictionary;
                        if (all == null) continue;
                        foreach (object v in all.Values)
                        {
                            var be = v as BlockEntity;
                            if (be == null || !(IsBush(be.Block) || (cuttings && IsBushCutting(be.Block))) || !BushOfTypes(be.Block, types)) continue;
                            BlockPos p = be.Pos;
                            if (!InSight(s, p.X, p.Y, p.Z, r)) continue;
                            found.Add(new KeyValuePair<double, BlockPos>(s.Eye.DistanceTo(MidOf(p)), p.Copy()));
                        }
                    }
                }
            }
            found.Sort((a, b) => a.Key.CompareTo(b.Key));
            var list = new List<BlockPos>();
            foreach (var kv in found) list.Add(kv.Value);
            return list;
        }

        /// <summary>Close enough to read the bush's info, and nothing solid between the eye and it (bushes and grass are looked past).</summary>
        bool ReadsBush(Vec3d eye, BlockPos p)
        {
            Vec3d mid = MidOf(p);
            double d = eye.DistanceTo(mid);
            if (d > SeeClose) return false;
            if (d < 0.6) return true;
            var to = new Vec3d(mid.X + (mid.X - eye.X) / d * 0.2, mid.Y + (mid.Y - eye.Y) / d * 0.2, mid.Z + (mid.Z - eye.Z) / d * 0.2);
            BlockSelection bs = LineMeets(eye, to, p);
            return bs != null && bs.Position.Equals(p);
        }

        static HashSet<long> CellKeys(JToken t)
        {
            var keys = new HashSet<long>();
            if (t is JArray a)
                foreach (JToken c in a)
                    if (c is JArray xyz && xyz.Count >= 3) keys.Add(Key(CellOf(xyz)));
            return keys;
        }

        IEnumerable<object> BushSkill(JObject o)
        {
            string act = ((string)o["act"] ?? "look").ToLowerInvariant();
            switch (act)
            {
                case "look":
                case "осмотр":
                    return BushLook(o);
                case "pick":
                case "собрать":
                    return BushPick(o);
                case "cut":
                case "черенок":
                    return BushCut(o);
                case "plant":
                case "посадить":
                    return BushPlant(o);
                case "feed":
                case "fertilize":
                case "удобрить":
                    return BushFeed(o);
                case "debug":
                    return BushDebugSteps(o);
            }
            throw new TaskFail("bush look|pick|cut|plant|feed [r=] [type=blueberry,…]");
        }

        IEnumerable<object> BushLook(JObject o)
        {
            int r = Math.Max(4, Math.Min(BushSeeR, (int?)o["r"] ?? 48));
            int n = Math.Max(1, Math.Min(64, (int?)o["n"] ?? 40));
            int close = Math.Max(0, Math.Min(12, (int?)o["close"] ?? 0));
            string[] types = BushTypes(o["type"]);
            HashSet<long> skip = CellKeys(o["skip"]);
            // A place to look at (bushes remembered from afar, «кусты искать»): walked to first, as a player goes there.
            if (o["x"] != null || o["pos"] != null)
            {
                Vec3d there = TargetOf(o);
                if (HorizDist(bot.ServerPos.XYZ, there) > 8)
                {
                    foreach (object st in WalkNear(there, "the bushes")) yield return st;
                }
            }
            Sight s = LookRound();
            Vec3d from = s.Eye;
            List<BlockPos> seen = BushesInSight(s, r, types, true);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            // Gone: a remembered place in sight that holds no bush now (dug up, burnt, eaten down to nothing).
            var gone = new JArray();
            if (o["known"] is JArray known)
            {
                foreach (JToken c in known)
                {
                    if (!(c is JArray xyz) || xyz.Count < 3) continue;
                    BlockPos p = CellOf(xyz);
                    if (Math.Sqrt(Sq(p.X + 0.5 - from.X) + Sq(p.Z + 0.5 - from.Z)) > r || IsBush(ba.GetBlock(p)) || IsBushCutting(ba.GetBlock(p))) continue;
                    if (InSight(s, p.X, p.Y, p.Z, r)) gone.Add(new JArray(p.X, p.Y, p.Z));
                }
            }
            // Read closely: up to `close` of the nearest not read from here, walked up to as a player goes to look.
            var read = new Dictionary<long, JObject>();
            int walked = 0, unreached = 0;
            foreach (BlockPos p in seen)
            {
                if (walked >= close) break;
                if (skip.Contains(Key(p)) || read.ContainsKey(Key(p)) || !IsBush(ba.GetBlock(p))) continue;
                if (ReadsBush(EyeAt(bot.ServerPos.XYZ), p)) continue;
                walked++;
                string fail = null;
                IEnumerator<object> reach = ReachToUse(p).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!reach.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return reach.Current;
                }
                if (fail != null) { unreached++; continue; }
                Block b = ba.GetBlock(p);
                if (!IsBush(b)) continue;
                FaceTowards(MidOf(p));
                yield return 0.4;
                read[Key(p)] = BushRow(p, b, BushAt(p), EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(p)));
                // and whatever else is close by on the way
                foreach (BlockPos q in seen)
                {
                    if (read.ContainsKey(Key(q)) || !ReadsBush(EyeAt(bot.ServerPos.XYZ), q)) continue;
                    Block qb = ba.GetBlock(q);
                    if (IsBush(qb)) read[Key(q)] = BushRow(q, qb, BushAt(q), EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(q)));
                }
            }
            var rows = new JArray();
            var kinds = new Dictionary<string, int[]>();          // type -> [bushes, ripe]
            var lines = new StringBuilder();
            int shown = 0, closeRead = 0, cuttingsSeen = 0;
            foreach (BlockPos p in seen)
            {
                Block b = ba.GetBlock(p);
                bool isCutting = IsBushCutting(b);
                if (!IsBush(b) && !isCutting) continue;
                JObject row;
                if (isCutting)
                {
                    Vec3d eye = EyeAt(bot.ServerPos.XYZ);
                    row = CuttingRow(p, b, ReadsBush(eye, p) ? eye.DistanceTo(MidOf(p)) : from.DistanceTo(MidOf(p)));
                    cuttingsSeen++;
                }
                else if (!read.TryGetValue(Key(p), out row))
                {
                    Vec3d eye = EyeAt(bot.ServerPos.XYZ);
                    row = ReadsBush(eye, p) ? BushRow(p, b, BushAt(p), eye.DistanceTo(MidOf(p))) : BushRow(p, b, BushAt(p), from.DistanceTo(MidOf(p)));
                }
                rows.Add(row);
                if (!isCutting)
                {
                    if (row["close"] != null) closeRead++;
                    string type = (string)row["type"];
                    int[] k;
                    if (!kinds.TryGetValue(type, out k)) kinds[type] = k = new int[2];
                    k[0]++;
                    if ((string)row["stage"] == "ripe") k[1]++;
                }
                if (shown++ < n) lines.Append(P(p)).Append(' ').Append(b.Code.ToShortString()).Append(" (").Append(N((double)row["d"])).Append(" m, ")
                    .Append(BushRest(row)).Append(")\n");
            }
            bushReport = new JObject { ["at"] = new JArray(Math.Round(from.X, 1), Math.Round(from.Y, 1), Math.Round(from.Z, 1)), ["r"] = r, ["rows"] = rows, ["gone"] = gone };
            bushReportJob = job == null ? null : job.Id;
            var head = new StringBuilder();
            int bushCount = rows.Count - cuttingsSeen;
            if (bushCount == 0) head.Append("no berry bushes in sight within ").Append(r).Append(" m");
            else
            {
                head.Append(bushCount).Append(" berry bush").Append(bushCount == 1 ? "" : "es").Append(" in sight within ").Append(r).Append(" m:");
                bool first = true;
                foreach (var kv in kinds)
                {
                    head.Append(first ? " " : ", ").Append(kv.Key).Append(' ').Append(kv.Value[0]);
                    if (kv.Value[1] > 0) head.Append(" (").Append(kv.Value[1]).Append(" ripe)");
                    first = false;
                }
                head.Append("; read closely ").Append(closeRead);
            }
            if (cuttingsSeen > 0) head.Append("; planted cuttings ").Append(cuttingsSeen);
            if (unreached > 0) head.Append("; ").Append(unreached).Append(" I could not get to");
            if (gone.Count > 0) head.Append("; ").Append(gone.Count).Append(" remembered gone");
            head.Append("\n");
            if (rows.Count > shown) lines.Append("…and ").Append(rows.Count - Math.Min(rows.Count, n)).Append(" more\n");
            lines.Append("(").Append(s.Sky ? "out under the sky: the surface up to " + r + " m and the air round me" : "no sky in sight (underground, indoors): only round me, up to " + SeeNear + " m")
                .Append(s.Unloaded > 0 ? "; part of the land round is not loaded, not seen" : "").Append(")");
            job.Status = head.ToString() + lines.ToString();
        }

        /// <summary>
        /// The berries of a ripe bush into the bag, as the game's harvest gives them to a player's hand
        /// (BEBehaviorFruitingBush.OnBlockInteractStop, which needs a player: its GetRipeDrops — the health and the
        /// traits' yield — and the bush back to mature). Without the game's method the animals' way: the berries fall
        /// by the bush (the caller picks them up). The berries' count, or -1 when they fell.
        /// </summary>
        int PickBushInto(BlockPos at, BEBehaviorFruitingBush fb, Dictionary<string, int> got, ref string full)
        {
            if (bushSetState == null)
                bushSetState = typeof(BEBehaviorFruitingBush).GetMethod("setGrowthState", BindingFlags.NonPublic | BindingFlags.Instance);
            ItemStack[] drops = bushSetState == null ? null : fb.GetRipeDrops(null);
            if (drops == null)
            {
                fb.ConsumeOnePortion(bot);
                fb.Blockentity.MarkDirty(true);
                return -1;
            }
            bushSetState.Invoke(fb, new object[] { EnumFruitingBushGrowthState.Mature });
            int n = 0;
            foreach (ItemStack st in drops)
            {
                if (st == null || st.StackSize <= 0) continue;
                int size = st.StackSize;
                string code = st.Collectible.Code.ToShortString();
                n += size;
                if (got != null) Count(got, code, size);
                ItemStack rest = PutInBag(st);
                if (rest != null)
                {
                    sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.AddCopy(0, 0.5, 0));
                    full = "my bag is full: " + rest.StackSize + " " + code + " on the ground";
                }
                sapi.World.Logger.Audit("{0} Took {1}x{2} from {3} at {4}.", botName, size, code, fb.Block.Code, at);
            }
            if (fb.HarvestableSound != null) sapi.World.PlaySoundAt(fb.HarvestableSound, at, 0, null);
            fb.Blockentity.MarkDirty(true);
            return n;
        }

        /// <summary>How long a player holds the right button on the bush: its harvest time, the clusters' trait.</summary>
        static double BushHold(Block b, BEBehaviorFruitingBush fb)
        {
            BlockBehaviorFruitingBush bh = b.GetBehavior<BlockBehaviorFruitingBush>();
            double t = bh == null ? 0.5 : bh.harvestTime;
            string[] traits = fb.BState == null ? null : fb.BState.Traits;
            if (traits != null && Array.IndexOf(traits, "weakclusteredberries") >= 0) t *= 1.35;
            else if (traits != null && Array.IndexOf(traits, "strongclusteredberries") >= 0) t *= 0.65;
            return Math.Max(0.4, t);
        }

        IEnumerable<object> BushPick(JObject o)
        {
            int r = Math.Max(4, Math.Min(48, (int?)o["r"] ?? 24));
            int n = Math.Max(1, Math.Min(64, (int?)o["n"] ?? 12));
            string[] types = BushTypes(o["type"]);
            Vec3d center = o["x"] != null || o["pos"] != null || o["player"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
            double away = HorizDist(bot.ServerPos.XYZ, center);
            if (away > r + 48) throw new TaskFail("that place is " + (int)away + " m away: go there first (goto), then pick");
            string forPlayer = ForPlayer(o);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var tried = new HashSet<long>();
            var got = new Dictionary<string, int>();
            var rows = new JArray();
            int picked = 0, unreached = 0, missed = 0;
            bool walkedOver = false;
            string full = null;
            while (picked < n && full == null)
            {
                // Looked for again from where it stands: walking from bush to bush, more come in sight.
                Sight s = LookRound();
                BlockPos at = null;
                foreach (BlockPos p in BushesInSight(s, BushStageR, types))
                {
                    if (tried.Contains(Key(p)) || HorizDist(MidOf(p), center) > r) continue;
                    BEBehaviorFruitingBush f = BushAt(p);
                    if (f == null || f.BState == null || f.BState.Growthstate != EnumFruitingBushGrowthState.Ripe) continue;
                    if (WorkBlocked(p, forPlayer) != null) { tried.Add(Key(p)); continue; }
                    at = p;
                    break;
                }
                if (at == null)
                {
                    // The berries are told only some way off: a place farther than that is walked to once, then looked at.
                    if (walkedOver || HorizDist(bot.ServerPos.XYZ, center) <= BushStageR / 2) break;
                    walkedOver = true;
                    string why = null;
                    IEnumerator<object> walk = WalkTo(center, 3).GetEnumerator();
                    while (true)
                    {
                        try
                        {
                            if (!walk.MoveNext()) break;
                        }
                        catch (TaskFail f)
                        {
                            why = f.Message;
                            break;
                        }
                        yield return walk.Current;
                    }
                    if (why != null) throw new TaskFail("could not get to the bushes at " + P(center) + ": " + why);
                    continue;
                }
                tried.Add(Key(at));
                string fail = null;
                IEnumerator<object> reach = ReachToUse(at).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!reach.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        fail = f.Message;
                        break;
                    }
                    yield return reach.Current;
                }
                if (fail != null)
                {
                    unreached++;
                    if (++missed >= 5) break;
                    continue;
                }
                missed = 0;
                Block b = ba.GetBlock(at);
                BEBehaviorFruitingBush fb = BushAt(at);
                if (!IsBush(b) || fb == null || fb.BState.Growthstate != EnumFruitingBushGrowthState.Ripe) continue;   // an animal was quicker
                FaceTowards(MidOf(at));
                PlayAnim("interactstatic");
                yield return BushHold(b, fb) + 0.3;
                StopAnim("interactstatic");
                if (fb.BState.Growthstate != EnumFruitingBushGrowthState.Ripe) continue;
                int gave = PickBushInto(at, fb, got, ref full);
                if (gave < 0)
                {
                    // fell by the bush: picked up as forage does
                    yield return 0.3;
                    foreach (EntityItem ei in GroundItems(MidOf(at), 3, st => st.Collectible.Code.Path.StartsWith("fruit-")))
                    {
                        if (!ei.Alive || ei.Itemstack == null) continue;
                        string bagFull = null;
                        int size = ei.Itemstack.StackSize;
                        string code = ei.Itemstack.Collectible.Code.ToShortString();
                        IEnumerator<object> pick = PickUp(ei).GetEnumerator();
                        while (true)
                        {
                            try
                            {
                                if (!pick.MoveNext()) break;
                            }
                            catch (TaskFail f)
                            {
                                bagFull = f.Message;
                                break;
                            }
                            yield return pick.Current;
                        }
                        if (bagFull != null) { full = bagFull; break; }
                        Count(got, code, size);
                    }
                }
                picked++;
                rows.Add(BushRow(at, b, fb, EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(at))));
                Progress("picked " + (got.Count == 0 ? "nothing yet" : Summary(got)) + " from " + picked + " bush" + (picked == 1 ? "" : "es"));
            }
            bushReport = new JObject { ["at"] = new JArray(Math.Round(bot.ServerPos.X, 1), Math.Round(bot.ServerPos.Y, 1), Math.Round(bot.ServerPos.Z, 1)), ["rows"] = rows, ["gone"] = new JArray(), ["picked"] = true };
            bushReportJob = job == null ? null : job.Id;
            if (picked == 0 && unreached == 0)
            {
                // The bushes there that are not ripe yet, the soonest named with its days (27.10 Железный Брод: Велимир's
                // cranberry was «ripening, ripe in about 2.8 days», and the answer said only «no ripe berries»).
                string soon = null;
                double soonD = double.MaxValue;
                foreach (BlockPos p in BushesInSight(LookRound(), BushStageR, types))
                {
                    if (HorizDist(MidOf(p), center) > r) continue;
                    BEBehaviorFruitingBush f = BushAt(p);
                    if (f == null || f.BState == null) continue;
                    JObject row = BushRow(p, ba.GetBlock(p), f, EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(p)));
                    double days = (double?)row["days"] ?? 999;
                    string stage = (string)row["stage"];
                    if (stage != "ripening" && stage != "flowering") continue;
                    if (days < soonD)
                    {
                        soonD = days;
                        soon = ba.GetBlock(p).Code.ToShortString() + " at " + P(p) + ": " + BushRest(row);
                    }
                }
                throw new TaskFail("no ripe berries in sight within " + r + " m of " + P(center) + (types == null ? "" : " (" + string.Join(", ", types) + ")")
                    + (soon == null ? "" : "; the soonest: " + soon));
            }
            job.Status = "picked " + (got.Count == 0 ? "nothing" : Summary(got)) + " from " + picked + " bush" + (picked == 1 ? "" : "es")
                + (unreached > 0 ? "; " + unreached + " out of my reach" : "") + (full != null ? "; stopped: " + full : "") + "; " + CarriedText();
        }

        /// <summary>Walks up to a place (3 m), as pick does to bushes farther than their berries are told; a fail ends the order.</summary>
        IEnumerable<object> WalkNear(Vec3d there, string what)
        {
            string why = null;
            IEnumerator<object> walk = WalkTo(there, 3).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!walk.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    why = f.Message;
                    break;
                }
                yield return walk.Current;
            }
            if (why != null) throw new TaskFail("could not get to " + what + " at " + P(there) + ": " + why);
        }

        /// <summary>Up to a block to use it with the hand; why not, or null.</summary>
        IEnumerable<object> ReachBush(BlockPos p, string[] why)
        {
            if (HorizDist(bot.ServerPos.XYZ, MidOf(p)) > 20)
            {
                IEnumerator<object> walk = WalkTo(MidOf(p), 3).GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!walk.MoveNext()) break;
                    }
                    catch (TaskFail f)
                    {
                        why[0] = f.Message;
                        yield break;
                    }
                    yield return walk.Current;
                }
            }
            IEnumerator<object> reach = ReachToUse(p).GetEnumerator();
            while (true)
            {
                try
                {
                    if (!reach.MoveNext()) break;
                }
                catch (TaskFail f)
                {
                    why[0] = f.Message;
                    yield break;
                }
                yield return reach.Current;
            }
        }

        /// <summary>
        /// A named place's block read with its land loaded: a bush of the memory far off, where the game had let the land
        /// go, read as air — «no blueberry there now» for bushes seen five minutes before (21.10 19:45 → 19:51 e428: Клод
        /// 125 m from them, three times, and the memory sent him to them again). block[0] null: the land still not loaded.
        /// </summary>
        IEnumerable<object> LoadedBlock(BlockPos p, Block[] block)
        {
            for (int i = 0; i < 20 && LoadArea(p.X, p.Z, p.X, p.Z) > 0; i++) yield return 0.25;
            block[0] = LoadArea(p.X, p.Z, p.X, p.Z) > 0 ? null : sapi.World.BlockAccessor.GetBlock(p);
        }

        /// <summary>The cells an order names: cells=[[x,y,z]…], or pos=/x= z= one; null when none.</summary>
        List<BlockPos> BushCells(JObject o)
        {
            var list = new List<BlockPos>();
            if (o["cells"] is JArray cells)
            {
                foreach (JToken c in cells)
                    if (c is JArray xyz && xyz.Count >= 3) list.Add(CellOf(xyz));
            }
            else if (o["pos"] != null || o["x"] != null)
            {
                Vec3d v = TargetOf(o);
                list.Add(new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0));
            }
            return list.Count == 0 ? null : list;
        }

        /// <summary>The cutting a bush gives (its cuttingBlockCode), carrying the bush's traits as the game's SetHarvested makes it.</summary>
        ItemStack BushCuttingStack(Block bush, BEBehaviorFruitingBush fb)
        {
            string code = bush.Attributes == null ? null : bush.Attributes["cuttingBlockCode"].AsString(null);
            Block cb = code == null ? null : sapi.World.GetBlock(AssetLocation.Create(code, bush.Code.Domain));
            if (cb == null) return null;
            var st = new ItemStack(cb, 1);
            st.Attributes.SetString("traits", string.Join(",", fb.BState.Traits ?? new string[0]));
            return st;
        }

        static double KnifeSpeed(ItemSlot hand)
        {
            var k = hand == null || hand.Empty ? null : hand.Itemstack.Collectible as ItemKnife;
            return k == null ? 1 : k.GetKnifeHarvestingSpeed(hand);
        }

        /// <summary>
        /// bush cut [cells=[[x,y,z]…] | pos=] [type=] [r=24] [n=1]: a cutting with a knife from each bush named (the best ones
        /// by the memory), else from the bushes in sight nearest first — a player reads close whether a cutting can be taken
        /// (once a year a bush), holds shift + right click with the knife for the bush's cuttingTime and gets a cutting with the
        /// bush's traits; the knife takes 3 wear.
        /// </summary>
        IEnumerable<object> BushCut(JObject o)
        {
            int r = Math.Max(4, Math.Min(48, (int?)o["r"] ?? 24));
            int n = Math.Max(1, Math.Min(16, (int?)o["n"] ?? 1));
            string[] types = BushTypes(o["type"]);
            string forPlayer = ForPlayer(o);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            IGameCalendar cal = sapi.World.Calendar;
            List<BlockPos> targets = BushCells(o);
            bool named = targets != null;
            if (!named) targets = BushesInSight(LookRound(), r, types);
            if (targets.Count == 0) throw new TaskFail("no berry bushes in sight within " + r + " m" + (types == null ? "" : " (" + string.Join(", ", types) + ")"));
            System.Func<ItemStack, bool> knife = st => st != null && st.Collectible != null && st.Collectible.Tool == EnumTool.Knife;
            if (!Equip(knife))
            {
                IEnumerator<object> spare = Fetch("knife").GetEnumerator();
                while (true)
                {
                    try
                    {
                        if (!spare.MoveNext()) break;
                    }
                    catch (TaskFail)
                    {
                        break;
                    }
                    yield return spare.Current;
                }
                Equip(knife);
            }
            if (bot.RightHandItemSlot.Empty || !knife(bot.RightHandItemSlot.Itemstack))
                throw new TaskFail("I need a knife to take a cutting from a berry bush (shift + right click with it, once a year a bush) - " + CarriedText());
            var got = new Dictionary<string, int>();
            var rows = new JArray();
            var gone = new JArray();                // named, read loaded, no bush nor cutting there: the memory forgets them
            var noWay = new JArray();               // no way to them from here (water, a ledge)
            var notes = new List<string>();
            int took = 0, tried = 0;
            foreach (BlockPos p in targets)
            {
                if (took >= n || tried >= n + 6) break;
                Block b = ba.GetBlock(p);
                if (named && !IsBush(b))
                {
                    var read = new Block[1];
                    foreach (object st in LoadedBlock(p, read)) yield return st;
                    if (read[0] == null) { notes.Add(P(p) + ": too far to tell (the land there is not loaded)"); continue; }
                    b = read[0];
                }
                if (!IsBush(b) || !BushOfTypes(b, types))
                {
                    if (named) notes.Add(P(p) + ": no " + (types == null ? "berry bush" : string.Join("/", types)) + " there now");
                    if (named && !IsBush(b) && !IsBushCutting(b)) gone.Add(new JArray(p.X, p.Y, p.Z));
                    continue;
                }
                string blocked = WorkBlocked(p, forPlayer);
                if (blocked != null) { notes.Add(P(p) + ": " + blocked); continue; }
                tried++;
                var why = new string[1];
                foreach (object st in ReachBush(p, why)) yield return st;
                if (why[0] != null)
                {
                    notes.Add(P(p) + ": " + why[0]);
                    noWay.Add(new JArray(p.X, p.Y, p.Z));      // not chosen again for a while (bushes.cut_candidates, e428)
                    continue;
                }
                BEBehaviorFruitingBush fb = BushAt(p);
                if (fb == null || fb.BState == null) continue;
                FaceTowards(MidOf(p));
                yield return 0.3;
                // Read as a player reads the block's info before taking one.
                double years = (cal.TotalDays - fb.BState.LastCuttingTakenTotalDays) / cal.DaysPerYear;
                if (years < 1)
                {
                    int months = (int)Math.Ceiling((1 - years) * 12);
                    notes.Add(P(p) + ": a cutting in " + months + " month" + (months == 1 ? "" : "s"));
                    rows.Add(BushRow(p, b, fb, EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(p))));
                    continue;
                }
                if ((bot.RightHandItemSlot.Empty || !knife(bot.RightHandItemSlot.Itemstack)) && !Equip(knife)) { notes.Add("my knife is gone"); break; }
                BlockBehaviorFruitingBush bh = b.GetBehavior<BlockBehaviorFruitingBush>();
                double secs = (bh == null ? 2 : bh.cuttingTime) * KnifeSpeed(bot.RightHandItemSlot) + 0.15;
                try
                {
                    bot.ServerControls.Sneak = true;
                    PlayAnim("interactstatic");
                    double until = Seconds + secs;
                    while (Seconds < until)
                    {
                        FaceTowards(MidOf(p));
                        yield return 0.1;
                    }
                }
                finally
                {
                    StopAnim("interactstatic");
                    if (bot != null) bot.ServerControls.Sneak = false;
                }
                if (BushAt(p) != fb) continue;                    // gone while I held it
                ItemStack cutting = BushCuttingStack(b, fb);
                if (cutting == null) { notes.Add(P(p) + ": the game gives no cutting of " + b.Code.ToShortString()); continue; }
                fb.BState.LastCuttingTakenTotalDays = cal.TotalDays;
                fb.Blockentity.MarkDirty(true);
                string label = CodeOf(cutting) + " (" + StackTraits(cutting) + ")";
                ItemStack rest = PutInBag(cutting);
                if (rest != null)
                {
                    sapi.World.SpawnItemEntity(rest, bot.ServerPos.XYZ.AddCopy(0, 0.5, 0));
                    notes.Add("my bag is full: the cutting from " + P(p) + " is on the ground by me");
                }
                Count(got, label, 1);
                sapi.World.Logger.Audit("{0} Took a cutting {1} from {2} at {3}.", botName, CodeOf(cutting), b.Code, p);
                took++;
                JObject row = BushRow(p, b, fb, EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(p)));
                row["justCut"] = true;
                rows.Add(row);
                Progress("took " + Summary(got));
                ItemSlot hand = bot.RightHandItemSlot;
                if (!hand.Empty)
                {
                    string had = CodeOf(hand);
                    hand.Itemstack.Collectible.DamageItem(sapi.World, bot, hand, 3);
                    hand.MarkDirty();
                    SyncGear();
                    if (hand.Empty) { notes.Add("my " + had + " broke"); break; }
                }
            }
            bushReport = new JObject { ["at"] = new JArray(Math.Round(bot.ServerPos.X, 1), Math.Round(bot.ServerPos.Y, 1), Math.Round(bot.ServerPos.Z, 1)), ["rows"] = rows, ["gone"] = gone, ["noWay"] = noWay, ["cut"] = true };
            bushReportJob = job == null ? null : job.Id;
            if (took == 0)
                throw new TaskFail("took no cutting: " + (notes.Count > 0 ? string.Join("; ", notes.ToArray()) : "no bush to take one from"));
            job.Status = "took " + took + " cutting" + (took == 1 ? "" : "s") + ": " + Summary(got)
                + "; a cutting keeps about 15 days, then dries to a stick - plant it on soil (bush plant)"
                + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : "") + "; " + CarriedText();
        }

        /// <summary>Soil the game takes a cutting on (a block with fertility) under the cell, the cell free, no bush or cutting
        /// closer than gap, the bot may work there; null when good.</summary>
        string BadForBush(BlockPos cell, Block cutting, int gap, List<BlockPos> planted, string forPlayer, bool soilInBag = false)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            Block soil = ba.GetBlock(cell.DownCopy(), BlockLayersAccess.Solid);
            if ((soil.Variant == null || !soil.Variant.ContainsKey("fertility")) && !(soilInBag && ForestFloor(soil)))
                return "no soil under it (" + (soil.Code == null ? "air" : soil.Code.ToShortString()) + ")";
            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
            if (at.Id != 0 && !IsClearablePlant(at) && !at.IsReplacableBy(cutting)) return "taken by " + at.Code.ToShortString();
            if (ba.GetBlock(cell, BlockLayersAccess.Fluid).Id != 0) return "water";
            foreach (BlockPos p in planted) if (Math.Max(Math.Abs(p.X - cell.X), Math.Abs(p.Z - cell.Z)) < gap) return "another bush right by it";
            var q = new BlockPos(0, 0, 0, 0);
            for (int dx = 1 - gap; dx < gap; dx++)
                for (int dz = 1 - gap; dz < gap; dz++)
                    for (int dy = -1; dy <= 1; dy++)
                    {
                        if (dx == 0 && dz == 0 && dy == 0) continue;
                        q.Set(cell.X + dx, cell.Y + dy, cell.Z + dz);
                        Block bl = ba.GetBlock(q, BlockLayersAccess.Solid);
                        if (IsBush(bl) || IsBushCutting(bl)) return "another bush right by it";
                    }
            if (Occupied(cell)) return "someone stands there";
            return WorkBlocked(cell, forPlayer);
        }

        /// <summary>Soil a cutting takes (a soil block with fertility), as it lies in the bag.</summary>
        static bool IsFertileSoil(ItemStack st) => st != null && st.Block != null && st.Block.Code != null
            && st.Block.Code.Path.StartsWith("soil-") && st.Block.Variant != null && st.Block.Variant.ContainsKey("fertility");

        /// <summary>The forest floor: no soil for a cutting, but a player digs it out and lays soil in its place.</summary>
        static bool ForestFloor(Block b) => b != null && b.Code != null && b.Code.Path.StartsWith("forestfloor");

        /// <summary>
        /// The forest floor under a cell made soil a cutting takes, as a player readies a spot for it: dug out (the shovel's
        /// work, DigBlock; the floor itself drops soil-low-none) and soil from the bag laid in its place (21.10 ~19:52 e429:
        /// Клод's «planted no cutting: no soil under it (forestfloor-1)» three times with soil-low-none ×2 in the bag; his
        /// agent gave up the cutting until the overseer told him to lay the soil himself). why[0]: why not.
        /// </summary>
        IEnumerable<object> SoilUnder(BlockPos cell, string[] why)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            BlockPos under = cell.DownCopy();
            Block ground = ba.GetBlock(under, BlockLayersAccess.Solid);
            if (ground.Variant != null && ground.Variant.ContainsKey("fertility")) yield break;
            var dug = new string[2];
            foreach (object s in DigBlock(under, dug)) yield return s;
            Block now = ba.GetBlock(under, BlockLayersAccess.Solid);
            if (now.Id != 0 && now.Replaceable < 6000)
            {
                why[0] = dug[1] ?? dug[0] ?? "could not dig out the " + ground.Code.ToShortString() + " under it";
                yield break;
            }
            int si = BagFind(IsFertileSoil);
            if (si < 0) { why[0] = "no soil left in my bag to lay under it"; yield break; }
            Block soil = bag[si].Itemstack.Block;
            ItemStack one = bag[si].TakeOut(1);
            bag[si].MarkDirty();
            ba.SetBlock(soil.BlockId, under, one);
            ba.TriggerNeighbourBlockUpdate(under);
            if (soil.Sounds != null && soil.Sounds.Place.Location != null) sapi.World.PlaySoundAt(soil.Sounds.Place, under, 0, null);
            SaveBag();
            yield return 0.3;
        }

        /// <summary>A cutting from the bag set into the cell as a player sets a block on the soil's top; null when it stands.</summary>
        string SetBushCutting(BlockPos cell, System.Func<ItemStack, bool> match)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            int bi = BagFind(match);
            if (bi < 0) return "no cuttings left";
            ItemStack st = bag[bi].Itemstack;
            Block block = st.Block;
            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
            if (at.Id != 0 && IsClearablePlant(at)) ba.BreakBlock(cell, null);
            // Clicked on the soil's top: the game looks under the placed cell for the soil (DidOffset).
            var sel = new BlockSelection { Position = cell.Copy(), Face = BlockFacing.UP, HitPosition = new Vec3d(0.5, 0, 0.5), DidOffset = true };
            ItemStack one = st.Clone();
            one.StackSize = 1;
            string fail = "";
            if (!block.TryPlaceBlock(sapi.World, null, one, sel, ref fail))
                return fail == "unsuitablesoil" ? "a cutting takes only soil" : "it does not take here (" + fail + ")";
            if (!IsBushCutting(ba.GetBlock(cell))) return "set, but the game made no cutting of it";
            sapi.World.PlaySoundAt(DirtSound, cell.X + 0.5, cell.Y, cell.Z + 0.5, null);
            bag[bi].TakeOut(1);
            bag[bi].MarkDirty();
            SaveBag();
            return null;
        }

        /// <summary>
        /// bush plant [type=] [cells=[[x,z]|[x,y,z]…] | x= z= | pos=] [r=4] [gap=2] [n=]: the cuttings from the bag onto soil,
        /// gap blocks apart (a bush stands in one block; a free one between is the way to pick and cut), nearest first.
        /// </summary>
        IEnumerable<object> BushPlant(JObject o)
        {
            string[] types = BushTypes(o["type"]);
            System.Func<ItemStack, bool> match = st => IsBushCuttingStack(st, types);
            if (!bot.RightHandItemSlot.Empty && match(bot.RightHandItemSlot.Itemstack)) Unequip();
            int bi0 = BagFind(match);
            if (bi0 < 0) throw new TaskFail("I have no berry bush cuttings" + (types == null ? "" : " of " + string.Join("/", types)) + " to plant (" + CarriedText() + ")");
            Block cuttingBlock = bag[bi0].Itemstack.Block;
            int gap = Math.Max(1, Math.Min(8, (int?)o["gap"] ?? 2));
            int n = Math.Max(1, Math.Min(64, (int?)o["n"] ?? 64));
            int r = Math.Max(1, Math.Min(16, (int?)o["r"] ?? 4));
            string forPlayer = ForPlayer(o);
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var holes = new List<BlockPos>();
            if (o["cells"] is JArray points)
            {
                foreach (JToken t in points)
                {
                    var c = t as JArray;
                    if (c == null || c.Count < 2) throw new TaskFail("cells=[[x,z],...] or [[x,y,z],...]");
                    int x = (int)c[0], z = (int)c[c.Count - 1];
                    for (int i = 0; i < 20 && LoadArea(x, z, x, z) > 0; i++) yield return 0.25;
                    int gy = c.Count == 3 ? (int)c[1] - 1 : ba.GetTerrainMapheightAt(new BlockPos(x, 0, z, 0));
                    holes.Add(new BlockPos(x, gy + 1, z, 0));
                }
            }
            else
            {
                Vec3d center = o["x"] != null || o["pos"] != null ? TargetOf(o) : bot.ServerPos.XYZ;
                if (HorizDist(bot.ServerPos.XYZ, center) > 8)
                {
                    foreach (object st in WalkNear(center, "the place to plant")) yield return st;
                    if (o["y"] == null && o["pos"] == null) center = TargetOf(o);     // its ground, now that it is loaded
                }
                int cx = (int)Math.Floor(center.X), cy = (int)Math.Floor(center.Y), cz = (int)Math.Floor(center.Z);
                // Rows gap apart from the place itself; each column's ground near the place's height (soil under air or grass).
                for (int dx = -r; dx <= r; dx++)
                    for (int dz = -r; dz <= r; dz++)
                    {
                        if (dx % gap != 0 || dz % gap != 0) continue;
                        for (int y = cy + 2; y >= cy - 3; y--)
                        {
                            var cell = new BlockPos(cx + dx, y, cz + dz, 0);
                            Block soil = ba.GetBlock(cell.DownCopy(), BlockLayersAccess.Solid);
                            if (soil.Id == 0 || soil.Replaceable >= 6000) continue;
                            Block at = ba.GetBlock(cell, BlockLayersAccess.Solid);
                            if (at.Id == 0 || IsClearablePlant(at)) holes.Add(cell);
                            break;
                        }
                    }
            }
            var planted = new List<BlockPos>();
            var kinds = new Dictionary<string, int>();
            var rows = new JArray();
            string why = null;
            while (planted.Count < n && BagFind(match) >= 0)
            {
                Vec3d me = bot.ServerPos.XYZ;
                holes.Sort((h1, h2) => (Sq(h1.X + 0.5 - me.X) + Sq(h1.Z + 0.5 - me.Z)).CompareTo(Sq(h2.X + 0.5 - me.X) + Sq(h2.Z + 0.5 - me.Z)));
                // Soil first; the forest floor only when no soil is there, with soil to lay under the cutting: in the bag, or the
                // floor's own (it drops soil-low-none) with a free place in the bag for it (e429).
                bool soilInBag = BagFind(IsFertileSoil) >= 0 || FreeSlots() > 0;
                BlockPos hole = null;
                var floor = new List<BlockPos>();
                while (holes.Count > 0)
                {
                    BlockPos c = holes[0];
                    holes.RemoveAt(0);
                    string no = BadForBush(c, cuttingBlock, gap, planted, forPlayer);
                    if (no != null && soilInBag && no.StartsWith("no soil under") && BadForBush(c, cuttingBlock, gap, planted, forPlayer, true) == null)
                    {
                        floor.Add(c);
                        continue;
                    }
                    if (no != null) { why = P(c) + ": " + no; continue; }
                    hole = c;
                    break;
                }
                if (hole == null && floor.Count > 0)
                {
                    hole = floor[0];
                    floor.RemoveAt(0);
                }
                holes.AddRange(floor);
                if (hole == null) break;
                string fail = null;
                IEnumerator<object> walk = ReachFor(hole).GetEnumerator();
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
                if (fail != null) { why = P(hole) + ": " + fail; continue; }
                var ready = new string[1];
                foreach (object st in SoilUnder(hole, ready)) yield return st;
                if (ready[0] != null) { why = P(hole) + ": " + ready[0]; continue; }
                FaceTowards(new Vec3d(hole.X + 0.5, hole.Y, hole.Z + 0.5));
                int bi = BagFind(match);
                string label = bi < 0 ? "?" : bag[bi].Itemstack.Block.Variant["type"] + " (" + StackTraits(bag[bi].Itemstack) + ")";
                PlayAnim("interactstatic");
                yield return 0.6;
                StopAnim("interactstatic");
                string no2 = SetBushCutting(hole, match);
                if (no2 != null) { why = P(hole) + ": " + no2; continue; }
                planted.Add(hole);
                Count(kinds, label, 1);
                rows.Add(CuttingRow(hole, ba.GetBlock(hole), 0));
                if (planted.Count % 4 == 0) Progress("planted " + planted.Count + " cuttings (" + Summary(kinds) + ")");
                yield return 0.3;
            }
            bushReport = new JObject { ["at"] = new JArray(Math.Round(bot.ServerPos.X, 1), Math.Round(bot.ServerPos.Y, 1), Math.Round(bot.ServerPos.Z, 1)), ["rows"] = rows, ["gone"] = new JArray(), ["planted"] = true };
            bushReportJob = job == null ? null : job.Id;
            // What to do next, said with the refusal (e429: «no soil under it» and nothing more, and the agent dropped the cutting).
            if (planted.Count == 0)
                throw new TaskFail("planted no cutting: " + (why ?? "no free soil there (gap " + gap + ")")
                    + (why != null && why.Contains("no soil") ? "; a cutting takes only soil: on the forest floor I dig the floor out and lay "
                        + "soil there myself when my bag has soil or a free place; elsewhere lay soil first (build what=soil-… cells=[[x,y-1,z]] "
                        + "replace=true, the soil dug nearby or from a store), or plant where the ground is soil (bush plant x= z=)" : ""));
            var list = new StringBuilder();
            foreach (BlockPos p in planted) list.Append(list.Length > 0 ? ";" : "").Append(P(p));
            double dpm = sapi.World.Calendar.DaysPerMonth;
            job.Status = "planted " + planted.Count + " cutting" + (planted.Count == 1 ? "" : "s") + " (" + Summary(kinds) + ") at " + list
                + "; a cutting grows into a planted bush in 2-4 months (" + N(2 * dpm) + "-" + N(4 * dpm) + " days); its health is the soil's N P K (feed it: bush feed)"
                + (BagFind(match) >= 0 ? "; cuttings left in my bag" : "");
        }

        /// <summary>
        /// bush feed [what=] [cells=[[x,y,z]…] | pos=] [r=16] [n=1]: fertilizer from the bag onto the soil of planted bushes, as
        /// a player right clicks the bush holding it (the game's BlockEntitySoilNutrition.OnBlockInteract): the soil takes its
        /// N P K slowly, up to 150 each. The poorest soil first; n handfuls a bush; a wild bush has no soil to feed.
        /// </summary>
        IEnumerable<object> BushFeed(JObject o)
        {
            int r = Math.Max(4, Math.Min(32, (int?)o["r"] ?? 16));
            int per = Math.Max(1, Math.Min(4, (int?)o["n"] ?? 1));
            string what = (string)o["what"];
            if (what == "fertilizer" || what == "удобрение") what = null;
            string[] types = BushTypes(o["type"]);
            string forPlayer = ForPlayer(o);
            System.Func<ItemStack, bool> isFert = st => IsFertilizer(st) && (what == null || st.Collectible.Code.Path.Contains(what));
            if (BagFind(isFert) < 0 && (bot.RightHandItemSlot.Empty || !isFert(bot.RightHandItemSlot.Itemstack)))
                throw new TaskFail("no fertilizer " + (what != null ? "like " + what + " " : "") + "in my bag (compost, bonemeal, saltpeter, potash); " + CarriedText());
            IBlockAccessor ba = sapi.World.BlockAccessor;
            List<BlockPos> targets = BushCells(o);
            bool named = targets != null;
            if (!named) targets = BushesInSight(LookRound(), r, types);
            var soils = new List<KeyValuePair<float, BlockPos>>();
            var notes = new List<string>();
            foreach (BlockPos p in targets)
            {
                Block b = ba.GetBlock(p);
                if (named && !IsBush(b))
                {
                    var read = new Block[1];
                    foreach (object st in LoadedBlock(p, read)) yield return st;     // a far one of the memory (e428)
                    b = read[0] ?? b;
                }
                if (!IsBush(b)) { if (named) notes.Add(P(p) + ": no berry bush there"); continue; }
                var soil = ba.GetBlockEntity(p.DownCopy()) as BlockEntitySoilNutrition;
                if (soil == null || b.Variant["state"] == "wild") { if (named) notes.Add(P(p) + ": a wild bush, no soil of its own to feed"); continue; }
                float[] npk = soil.Nutrients;
                soils.Add(new KeyValuePair<float, BlockPos>((npk[0] + npk[1] + npk[2]) / 3f, p));
            }
            if (soils.Count == 0) throw new TaskFail("no planted berry bush " + (named ? "there" : "in sight within " + r + " m") + " to feed" + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : ""));
            soils.Sort((a, b2) => a.Key.CompareTo(b2.Key));
            var rows = new JArray();
            int fed = 0, used = 0;
            foreach (var kv in soils)
            {
                BlockPos p = kv.Value;
                string blocked = WorkBlocked(p, forPlayer);
                if (blocked != null) { notes.Add(P(p) + ": " + blocked); continue; }
                if (!Equip(isFert)) break;
                var why = new string[1];
                foreach (object st in ReachBush(p, why)) yield return st;
                if (why[0] != null) { notes.Add(P(p) + ": " + why[0]); continue; }
                var soil = ba.GetBlockEntity(p.DownCopy()) as BlockEntitySoilNutrition;
                if (soil == null) continue;
                FaceTowards(MidOf(p));
                int here = 0;
                for (int k = 0; k < per; k++)
                {
                    if (!Equip(isFert)) break;
                    PlayAnim("interactstatic");
                    yield return 0.5;
                    StopAnim("interactstatic");
                    if (Fertilize(soil, bot.RightHandItemSlot) <= 0) { if (here == 0) notes.Add(P(p) + ": its soil holds all it can of that"); break; }
                    here++;
                    used++;
                }
                if (here > 0) fed++;
                rows.Add(BushRow(p, ba.GetBlock(p), BushAt(p), EyeAt(bot.ServerPos.XYZ).DistanceTo(MidOf(p))));
            }
            SyncGear();
            bushReport = new JObject { ["at"] = new JArray(Math.Round(bot.ServerPos.X, 1), Math.Round(bot.ServerPos.Y, 1), Math.Round(bot.ServerPos.Z, 1)), ["rows"] = rows, ["gone"] = new JArray(), ["fed"] = true };
            bushReportJob = job == null ? null : job.Id;
            if (fed == 0) throw new TaskFail("fed no bush" + (notes.Count > 0 ? ": " + string.Join("; ", notes.ToArray()) : ""));
            job.Status = "fed " + fed + " planted bush" + (fed == 1 ? "" : "es") + " (" + used + " handful" + (used == 1 ? "" : "s") + "); the soil takes it slowly, a little each game hour"
                + (notes.Count > 0 ? " [" + string.Join("; ", notes.ToArray()) + "]" : "") + "; " + CarriedText();
        }

        IEnumerable<object> BushDebugSteps(JObject o)
        {
            job.Status = BushDebug(o);
            yield break;
        }

        /// <summary>bush debug pos= [stage=…] [traits=a,b|none] [health=…] [cut=months ago] [days=] [soil=n,p,k] (test servers
        /// only, by claudebot-debug.txt): the bush set as its seasons would have; a planted cutting: [days=] [grow=true] (it
        /// turns into a bush at its next check, within 10 s).</summary>
        string BushDebug(JObject o)
        {
            if (!File.Exists(Path.Combine(GamePaths.DataPath, "claudebot-debug.txt"))) throw new TaskFail("debug orders are off on this server");
            Vec3d v = TargetOf(o);
            var p = new BlockPos((int)Math.Floor(v.X), (int)Math.Floor(v.Y), (int)Math.Floor(v.Z), 0);
            Block b = sapi.World.BlockAccessor.GetBlock(p);
            IGameCalendar cal = sapi.World.Calendar;
            if (IsBushCutting(b))
            {
                BEBehaviorFruitingBushCutting c = BushCuttingAt(p);
                if (c == null) throw new TaskFail("a cutting block with no growth at " + P(p));
                if (o["days"] != null) c.matureTotalDays = cal.TotalDays + (double)o["days"];
                if ((bool?)o["grow"] ?? false) c.matureTotalDays = cal.TotalDays - 0.01;
                c.Blockentity.MarkDirty(true);
                return "cutting at " + P(p) + " now: " + BushRest(CuttingRow(p, b, 0));
            }
            BEBehaviorFruitingBush fb = BushAt(p);
            if (!IsBush(b) || fb == null) throw new TaskFail("no berry bush at " + P(p));
            if (o["soil"] != null)
            {
                var soil = sapi.World.BlockAccessor.GetBlockEntity(p.DownCopy()) as BlockEntitySoilNutrition;
                float[] want = Pats(o["soil"]) == null ? null : Array.ConvertAll(Pats(o["soil"]), s => float.Parse(s, System.Globalization.CultureInfo.InvariantCulture));
                if (soil == null || want == null || want.Length < 3) throw new TaskFail("soil=n,p,k for a planted bush (its soil has nutrients)");
                for (int i = 0; i < 3; i++) soil.Nutrients[i] = want[i];
                soil.MarkDirty(true);
            }
            string stage = (string)o["stage"];
            if (stage != null)
            {
                int i = Array.IndexOf(BushStages, stage.ToLowerInvariant());
                if (i < 0) throw new TaskFail("stage=" + string.Join("|", BushStages));
                if (bushSetState == null)
                    bushSetState = typeof(BEBehaviorFruitingBush).GetMethod("setGrowthState", BindingFlags.NonPublic | BindingFlags.Instance);
                if (bushSetState == null) throw new TaskFail("the game's setGrowthState is not there");
                bushSetState.Invoke(fb, new object[] { (EnumFruitingBushGrowthState)i });
                if (i == 0) fb.BState.MatureTotalDays = cal.TotalDays + ((double?)o["days"] ?? 20);
                else if (o["days"] != null) fb.BState.TransitionHoursLeft = (double)o["days"] * cal.HoursPerDay;
            }
            if (o["traits"] != null)
            {
                string t = ((string)o["traits"] ?? "").Trim();
                fb.BState.Traits = t.Length == 0 || t == "none" ? new string[0] : t.Split(new[] { ',', ' ' }, StringSplitOptions.RemoveEmptyEntries);
            }
            if (o["health"] != null)
            {
                int h = Array.IndexOf(BushHealth, ((string)o["health"]).ToLowerInvariant());
                if (h < 0) throw new TaskFail("health=" + string.Join("|", BushHealth));
                fb.BState.WildBushState = (EnumFruitingBushHealthState)h;
            }
            if (o["cut"] != null) fb.BState.LastCuttingTakenTotalDays = cal.TotalDays - (double)o["cut"] * cal.DaysPerMonth;
            fb.Blockentity.MarkDirty(true);
            return "bush at " + P(p) + " now: " + BushRest(BushRow(p, b, fb, 0));
        }
    }
}
