using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The village's slow works by the fire — a pit kiln firing, a charcoal pit smouldering — and who lit them (23.10 iron lab:
    /// two crucibles fired at 11:41 lay in the kiln for three hours, a bowl since 13:11, the charcoal pit burnt down at 13:20
    /// and no one had its charcoal: nobody knew; Мирослав stood three steps from the kiln in the ground asking where it was).
    ///
    /// claudebots/works.json {"works": [{key, kind: kiln|charcoal, pos, bot, name, state, what, lit, until, t}]}: written when a
    /// resident lights one (Clay.cs, Charcoal.cs), looked at by every resident's tick where its land is loaded. state:
    /// burning; ready — fired / burnt to charcoal, to be taken (kiln take, яма выкопать); out — the kiln went out unfired (rain);
    /// gone — the pit burnt away with no charcoal. A change to ready / out / gone is a notice ("what": "ready") for the one who lit
    /// it and for the elder of its village. A work emptied is dropped from the list.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        static JArray works;                    // shared by all the residents of this server (one main thread)
        static DateTime worksStamp;             // the file as last read or written: changed from outside (the panel) — read again
        double worksNext;
        const double BloomGrace = 90;          // seconds after a bloomery's ignition it is not taken for «out» (parked.py waits on it)

        static string WorksPath => Path.Combine(GamePaths.DataPath, "claudebots", "works.json");

        static JArray Works()
        {
            DateTime stamp = File.Exists(WorksPath) ? File.GetLastWriteTimeUtc(WorksPath) : DateTime.MinValue;
            if (works != null && stamp == worksStamp) return works;
            works = new JArray();
            worksStamp = stamp;
            try
            {
                if (File.Exists(WorksPath))
                {
                    var o = JObject.Parse(File.ReadAllText(WorksPath));
                    if (o["works"] is JArray a) works = a;
                }
            }
            catch (Exception) { works = new JArray(); }
            return works;
        }

        static void SaveWorks()
        {
            try
            {
                string tmp = WorksPath + ".tmp";
                File.WriteAllText(tmp, new JObject { ["works"] = Works() }.ToString(Newtonsoft.Json.Formatting.Indented));
                if (File.Exists(WorksPath)) File.Delete(WorksPath);
                File.Move(tmp, WorksPath);
                worksStamp = File.GetLastWriteTimeUtc(WorksPath);
            }
            catch (Exception) { }
        }

        static double UnixNow => (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds;

        /// <summary>A work this resident has just lit: kiln (the pit kiln's cell) or charcoal (the pit's lid).</summary>
        void RecordWork(string kind, BlockPos pos, string what, double hoursLeft)
        {
            string key = pos.X + "," + pos.Y + "," + pos.Z;
            JArray all = Works();
            for (int i = all.Count - 1; i >= 0; i--) if ((string)all[i]["key"] == key) all.RemoveAt(i);
            all.Add(new JObject
            {
                ["key"] = key, ["kind"] = kind, ["pos"] = new JArray(pos.X, pos.Y, pos.Z), ["bot"] = def.Id.ToString(), ["name"] = botName,
                ["state"] = "burning", ["what"] = what, ["lit"] = Math.Round(UnixNow), ["until"] = Math.Round(UnixNow + RealMinutes(hoursLeft) * 60), ["t"] = Math.Round(UnixNow)
            });
            SaveWorks();
        }

        /// <summary>A work at this cell is in the list already (a batch taken up again finds its own record).</summary>
        static bool WorkKnown(BlockPos pos)
        {
            string key = pos.X + "," + pos.Y + "," + pos.Z;
            foreach (JToken t in Works()) if ((string)t["key"] == key) return true;
            return false;
        }

        /// <summary>Every 15 s: the works whose land is loaded, looked at as they are now.</summary>
        void WorksTick()
        {
            if (Seconds < worksNext) return;
            worksNext = Seconds + 15;
            JArray all = Works();
            if (all.Count == 0) return;
            IBlockAccessor ba = sapi.World.BlockAccessor;
            bool changed = false;
            for (int i = all.Count - 1; i >= 0; i--)
            {
                var w = (JObject)all[i];
                var p = w["pos"] as JArray;
                if (p == null || p.Count != 3) { all.RemoveAt(i); changed = true; continue; }
                var pos = new BlockPos((int)p[0], (int)p[1], (int)p[2], 0);
                if (ba.GetChunkAtBlockPos(pos) == null) continue;
                string was = (string)w["state"], now = was, what = (string)w["what"];
                if ((string)w["kind"] == "kiln")
                {
                    BlockEntity be = ba.GetBlockEntity(pos);
                    if (be is BlockEntityPitKiln pk)
                    {
                        if (!pk.Lit && pk.IsComplete) now = "out";
                        else if (pk.Lit)
                        {
                            now = "burning";
                            // Its end by the pit itself, not by the clock at lighting (17.11 e157 «Проба»: Гостомысл's pit lit
                            // 11:44 «for about 40 min» still burned at 15:05 — the game's hours stand while the server is
                            // down — and the record's stale end made the resident's parked goal «догорела» every 10 s).
                            double until = Math.Round(UnixNow + RealMinutes(Math.Max(0, pk.BurningUntilTotalHours - sapi.World.Calendar.TotalHours)) * 60);
                            if (Math.Abs(until - ((double?)w["until"] ?? 0)) > 90)
                            {
                                w["until"] = until;
                                changed = true;
                            }
                        }
                    }
                    else if (be is BlockEntityGroundStorage gs && !gs.Inventory.Empty)
                    {
                        now = "ready";
                        what = InventorySummary(gs.Inventory);
                    }
                    else { all.RemoveAt(i); changed = true; continue; }          // taken out: done with
                }
                else if ((string)w["kind"] == "bloomery")
                {
                    // 15.11: a bloomery smelts 10 game hours by itself; its bloom lies in the output slot till taken
                    if (!(ba.GetBlockEntity(pos) is BlockEntityBloomery bl)) { all.RemoveAt(i); changed = true; continue; }
                    InventoryBase inv = BloomInv(bl);
                    if (bl.IsBurning) now = "burning";
                    else if (!inv[2].Empty) { now = "ready"; what = CodeOf(inv[2]) + " x" + inv[2].StackSize; }
                    // just lit: the game's burning flag may lag the ignition a tick — not «went out» in the first minute
                    else if (!inv[1].Empty && UnixNow - ((double?)w["lit"] ?? 0) < BloomGrace) now = was;
                    else if (!inv[1].Empty) { now = "out"; what = "ore left unsmelted: " + CodeOf(inv[1]) + " x" + inv[1].StackSize; }
                    else { all.RemoveAt(i); changed = true; continue; }          // emptied: done with
                }
                else
                {
                    if (ba.GetBlock(pos) is BlockCharcoalPit) now = "burning";
                    else
                    {
                        int piles = 0, coal = 0;
                        foreach (BlockPos c in CoalAround(pos))
                        {
                            piles++;
                            coal += CoalLayers(ba.GetBlock(c));
                        }
                        if (piles > 0)
                        {
                            now = "ready";
                            what = piles + " piles of charcoal, about " + coal + " charcoal";
                        }
                        else if (was == "ready" || was == "gone") { all.RemoveAt(i); changed = true; continue; }    // dug out
                        else { now = "gone"; what = "no charcoal: the wood burnt away (a gap in the cover?)"; }
                    }
                }
                if (now == was && what == (string)w["what"]) continue;
                w["state"] = now;
                w["what"] = what;
                w["t"] = Math.Round(UnixNow);
                changed = true;
                if (now != was && now != "burning") TellWork(w, pos);
            }
            if (changed) SaveWorks();
        }

        static int CoalLayers(Block b)
        {
            string c = b?.Code?.Path ?? "";
            if (!c.StartsWith("charcoalpile-")) return 0;
            int n;
            return int.TryParse(c.Substring("charcoalpile-".Length), out n) ? n : 1;
        }

        /// <summary>The charcoal piles of a burnt pit: those joined to its lid's cell, down and round (as the pit's wood was).</summary>
        List<BlockPos> CoalAround(BlockPos lid)
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            var found = new List<BlockPos>();
            var seen = new HashSet<long> { Key(lid) };
            var q = new Queue<BlockPos>();
            q.Enqueue(lid);
            while (q.Count > 0 && found.Count < 1400)       // 22.11 ямы любого размера до 11×11×11: 1331 piles at most
            {
                BlockPos c = q.Dequeue();
                bool coal = CoalLayers(ba.GetBlock(c)) > 0;
                if (coal) found.Add(c);
                if (!coal && !c.Equals(lid)) continue;
                foreach (BlockFacing f in BlockFacing.ALLFACES)
                {
                    BlockPos n = c.AddCopy(f);
                    if (Math.Abs(n.X - lid.X) > 11 || Math.Abs(n.Z - lid.Z) > 11 || n.Y > lid.Y || lid.Y - n.Y > 11) continue;
                    if (seen.Add(Key(n))) q.Enqueue(n);
                }
            }
            return found;
        }

        static string InventorySummary(IInventory inv)
        {
            var d = new Dictionary<string, int>();
            for (int k = 0; k < inv.Count; k++)
            {
                if (inv[k] == null || inv[k].Empty) continue;
                string c = inv[k].Itemstack.Collectible.Code.ToShortString();
                int n;
                d.TryGetValue(c, out n);
                d[c] = n + inv[k].StackSize;
            }
            var parts = new List<string>();
            foreach (var kv in d) parts.Add(kv.Key + " x" + kv.Value);
            return string.Join(", ", parts.ToArray());
        }

        /// <summary>The news of a work to the one who lit it and to the elder of its village (both, when they are residents here).</summary>
        void TellWork(JObject w, BlockPos pos)
        {
            string at = pos.X + "," + pos.Y + "," + pos.Z, state = (string)w["state"], kind = (string)w["kind"];
            string text = kind == "kiln"
                ? (state == "ready" ? "the pit kiln at " + at + " has fired: " + w["what"] + " — take it out: kiln take=true at=" + at
                    : "the pit kiln at " + at + " went out before it fired (rain or snow on it?) — light it again: kiln at=" + at)
                : kind == "bloomery"
                ? (state == "ready" ? "the bloomery at " + at + " has smelted: " + w["what"] + " — take it out: bloomery action=take pos=" + at
                    : "the bloomery at " + at + " went out: " + w["what"])
                : (state == "ready" ? "the charcoal pit at " + at + " has burnt down: " + w["what"] + " — dig it out: яма выкопать at=" + at
                    : "the charcoal pit at " + at + " burnt out with " + w["what"]);
            string lighter = (string)w["bot"];
            var to = new List<string> { lighter };
            foreach (string elder in ElderOf(lighter)) if (!to.Contains(elder)) to.Add(elder);
            foreach (ClaudeBotSystem b in mgr.Bots)
            {
                if (b == null || b.def == null || !to.Contains(b.def.Id.ToString())) continue;
                JObject e = b.NoticeEv("ready");
                e["work"] = kind;
                e["state"] = state;
                e["pos"] = new JArray(pos.X, pos.Y, pos.Z);
                e["by"] = (string)w["name"];
                e["items"] = (string)w["what"];
                e["mine"] = b.def.Id.ToString() == lighter;
                e["text"] = (b.def.Id.ToString() == lighter ? "yours: " : (string)w["name"] + "'s: ") + text;
                b.Notice(e);
            }
            Log("works: " + w["name"] + "'s " + kind + " at " + at + " " + state + " (" + w["what"] + "), told " + string.Join(", ", to.ToArray()));
        }

        /// <summary>The elder (founder, or one holding the office «elder»: "elder": true; the old "role": "elder" too) of the village the resident lives in, by claudebots/village.json.</summary>
        static List<string> ElderOf(string bot)
        {
            var found = new List<string>();
            try
            {
                var v = JObject.Parse(File.ReadAllText(Path.Combine(GamePaths.DataPath, "claudebots", "village.json")));
                var members = v["members"] as JObject;
                string vid = members?[bot]?["village"]?.ToString();
                if (vid == null) return found;
                if (v["villages"] is JArray vs)
                    foreach (JToken t in vs)
                        if (t["id"]?.ToString() == vid && t["founded"]?["who"] != null) found.Add(t["founded"]["who"].ToString());
                if (members != null)
                    foreach (var kv in members)
                        if (kv.Value?["village"]?.ToString() == vid && (kv.Value?["elder"]?.Type == JTokenType.Boolean && (bool)kv.Value["elder"] || (string)kv.Value?["role"] == "elder") && !found.Contains(kv.Key)) found.Add(kv.Key);
            }
            catch (Exception) { }
            return found;
        }
    }
}
