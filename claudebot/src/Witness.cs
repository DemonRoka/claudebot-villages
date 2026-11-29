using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// Witnesses (21.11, docs/witnesses.md; docs/world-events-catalog.md §1.4, §6; the user's rule: a theft is known only to
    /// whoever saw it, a death only to its witnesses). One mechanism for every event: the residents near the place are
    /// taken from the bodies already in memory (one pass over the manager's list, no search of the world's entities), and
    /// each looks with its own eyes (Eyes.cs SightClear: no x-ray) — at most two lines of sight a resident an event:
    ///   seen  — within the event's sight range, awake, a clear line to the main one (the player at a store, the one hurt
    ///           or dying) or to the other one (the striker, the killer) or to the store's cell;
    ///   heard — within the hearing range, no line (or asleep): it knows something happened there, not who.
    /// What a witness learns goes into its own events.jsonl as a notice (witness: store|death|hit), past the notices'
    /// per-minute limit (these are few and must not be lost), soul or not; the Python side (witness.py) writes it into
    /// its own memory. Nobody else is told: no shared knowledge, each knows what it saw or what it is told.
    /// Ranges (catalog §6): a store deed 12 m by sight only; a blow 24 m seen / 32 m heard; a death 32 m seen / 24 m heard.
    /// </summary>
    public partial class BotManager
    {
        internal const double StoreSeeR = 12, HitSeeR = 24, HitHearR = 32, DeathSeeR = 32, DeathHearR = 24;

        const double BlowsWindow = 30;          // s: a player's blows at one resident counted together for «again»

        internal class Witnessing
        {
            public ClaudeBotSystem Bot;
            public bool Seen, SawMain, SawOther;    // Seen: something of it (for a store, its cell is enough); SawMain: the main one
            public double D;
        }

        readonly Dictionary<string, List<double>> blowsAt = new Dictionary<string, List<double>>();
        long witnessLooks, witnessRays;

        /// <summary>
        /// Who of the residents saw or heard an event at `at`: main — the one it happened to or the doer (a player at a
        /// store, the one hurt or dying), other — the striker or killer (or null), cell — the store's cell (or null).
        /// except: the one it happened to (it knows by itself); a resident that is the main or the other one is no witness.
        /// </summary>
        internal List<Witnessing> Witnesses(Vec3d at, int dim, Entity main, Entity other, BlockPos cell, double seeR, double hearR, ClaudeBotSystem except)
        {
            var list = new List<Witnessing>();
            if (at == null) return list;
            double r = Math.Max(seeR, hearR);
            foreach (ClaudeBotSystem b in All())
            {
                if (b == except || b.Def == null || b.Def.Dead) continue;
                Entity body = b.Body;
                if (body == null || !body.Alive || body.ServerPos.Dimension != dim || body == main || body == other) continue;
                double d = body.ServerPos.DistanceTo(at);
                if (d > r) continue;
                bool sawMain = false, sawOther = false, seen = false;
                if (d <= seeR)
                {
                    witnessLooks++;
                    int rays = 0;
                    seen = b.SeesEvent(main, other, cell, out sawMain, out sawOther, ref rays);
                    witnessRays += rays;
                }
                if (!seen && d > hearR) continue;
                list.Add(new Witnessing { Bot = b, Seen = seen, SawMain = seen && sawMain, SawOther = seen && sawOther, D = d });
            }
            return list;
        }

        internal static string NameOf(Entity e)
        {
            if (e == null) return null;
            if (e is EntityPlayer ep && ep.Player != null) return ep.Player.PlayerName;
            try { return e.GetName() ?? e.Code?.Path; }
            catch (Exception) { return e.Code?.Path ?? "?"; }      // (a body without its properties)
        }

        static JArray PosOf(Vec3d p) => new JArray(Math.Round(p.X, 1), Math.Round(p.Y, 1), Math.Round(p.Z, 1));

        /// <summary>
        /// A resident died (Body.cs OnEntityDeath, its own body, once): those who saw it learn who died, where and by whom
        /// (the killer named only to one who saw the killer too); those near who only heard it, that someone cried out and
        /// fell silent there. Returns {seen_by, heard_by} for dead.json.
        /// </summary>
        internal JObject WitnessDeath(ClaudeBotSystem dead, Entity body, DamageSource src)
        {
            var rec = new JObject { ["seen_by"] = new JArray(), ["heard_by"] = new JArray() };
            if (body == null) return rec;
            Entity killer = src?.GetCauseEntity() ?? src?.SourceEntity;
            if (killer != null && (killer == body || killer.ServerPos.Dimension != body.ServerPos.Dimension
                || killer.ServerPos.DistanceTo(body.ServerPos.XYZ) > 64)) killer = null;
            Vec3d at = body.ServerPos.XYZ;
            foreach (Witnessing w in Witnesses(at, body.ServerPos.Dimension, body, killer, null, DeathSeeR, DeathHearR, dead))
            {
                JObject e = w.Bot.WitnessEv("death");
                e["pos"] = PosOf(at);
                e["d"] = Math.Round(w.D, 1);
                e["seen"] = w.Seen;
                if (w.Seen)
                {
                    e["who"] = dead.Name;
                    e["bot"] = dead.Def.Id;
                    if (src != null)
                    {
                        e["cause"] = src.Type.ToString();
                        e["source"] = src.Source.ToString();
                    }
                    if (killer != null && w.SawOther)
                    {
                        e["by"] = NameOf(killer);
                        e["byCode"] = killer.Code?.ToShortString();
                        if (killer is EntityPlayer) e["player"] = true;
                    }
                    else if (killer != null) e["byUnseen"] = true;      // struck down by someone it did not see
                    ((JArray)rec["seen_by"]).Add(w.Bot.Def.Id);
                }
                else ((JArray)rec["heard_by"]).Add(w.Bot.Def.Id);
                w.Bot.Witnessed(e);
            }
            if (((JArray)rec["seen_by"]).Count + ((JArray)rec["heard_by"]).Count > 0)
                sapi.Logger.Notification("[ClaudeBot] witnesses of {0}'s death: seen {1}, heard {2}", dead.Name,
                    rec["seen_by"].ToString(Newtonsoft.Json.Formatting.None), rec["heard_by"].ToString(Newtonsoft.Json.Formatting.None));
            return rec;
        }

        /// <summary>
        /// A player's blow at a resident, as the victim's hurt event goes out (Wounds.cs FlushHurt: one a striker every 5 s,
        /// the blows between summed in it). Who saw it learns who struck whom and whether it is again (repeated: on purpose
        /// by PlayerDefense's rule, or blows ≥ 2 within 30 s) — the striker named only if seen; those near who only heard
        /// it learn of a fight there, and only when it is one (repeated), not of a single knock.
        /// </summary>
        internal void WitnessHurt(ClaudeBotSystem victim, JObject hurt, Entity by)
        {
            Entity body = victim?.Body;
            if (body == null || hurt == null) return;
            int blows = (int?)hurt["more"] ?? 1;
            string key = victim.Def.Id + ":" + ((long?)hurt["byId"] ?? 0);
            double now = sapi.World.ElapsedMilliseconds / 1000.0;
            List<double> times;
            if (!blowsAt.TryGetValue(key, out times)) blowsAt[key] = times = new List<double>();
            times.RemoveAll(t => now - t > BlowsWindow);
            for (int i = 0; i < Math.Max(1, blows); i++) times.Add(now);
            if (blowsAt.Count > 200) blowsAt.Clear();
            bool deliberate = (bool?)hurt["deliberate"] ?? false;
            bool repeated = deliberate || times.Count >= 2;
            if (by != null && (by.ServerPos.Dimension != body.ServerPos.Dimension || by.ServerPos.DistanceTo(body.ServerPos.XYZ) > 64)) by = null;
            Vec3d at = body.ServerPos.XYZ;
            int seenN = 0, heardN = 0;
            foreach (Witnessing w in Witnesses(at, body.ServerPos.Dimension, body, by, null, HitSeeR, HitHearR, victim))
            {
                if (!w.Seen && !repeated) continue;
                JObject e = w.Bot.WitnessEv("hit");
                e["pos"] = PosOf(at);
                e["d"] = Math.Round(w.D, 1);
                e["seen"] = w.Seen;
                e["repeated"] = repeated;
                if (w.Seen)
                {
                    e["who"] = victim.Name;
                    e["bot"] = victim.Def.Id;
                    e["blows"] = times.Count;
                    if (deliberate) e["deliberate"] = true;
                    if (hurt["hp"] != null && hurt["hpMax"] != null && (double)hurt["hpMax"] > 0)
                        e["hpShare"] = Math.Round((double)hurt["hp"] / (double)hurt["hpMax"], 2);
                    if (w.SawOther || (by == null && hurt["by"] != null && w.D < 6))
                    {
                        e["by"] = by != null ? NameOf(by) : (string)hurt["by"];
                        if ((bool?)hurt["player"] == true) e["player"] = true;
                    }
                    seenN++;
                }
                else heardN++;
                w.Bot.Witnessed(e);
            }
            if (seenN + heardN > 0)
                sapi.Logger.Notification("[ClaudeBot] witnesses of a blow at {0}: seen {1}, heard {2}, repeated {3}", victim.Name, seenN, heardN, repeated);
        }
    }

    public partial class ClaudeBotSystem
    {
        internal string Name => botName;

        internal JObject WitnessEv(string what)
        {
            JObject e = NoticeEv(what);
            e["witness"] = what;
            return e;
        }

        /// <summary>A witness notice: always written (not under NoticesPerMinute, never folded), soul or not.</summary>
        internal void Witnessed(JObject e)
        {
            try
            {
                if (bot == null || !bot.Alive) return;
                Emit(e);
                noticesTold++;
                lastNotices.Add(e);
                while (lastNotices.Count > 8) lastNotices.RemoveAt(0);
            }
            catch (Exception ex)
            {
                SenseFail("witness", ex);
            }
        }

        /// <summary>
        /// Whether this resident sees an event with its own eyes, at most two lines: the main one's head, then the other's
        /// head (the other close by the main one seen: seen too); with no other, the store's cell (or, with no main one,
        /// the cell twice) — only «someone at the store» (sawMain false: a cell seen tells no name); else the main one's
        /// middle. Asleep: nothing seen.
        /// </summary>
        internal bool SeesEvent(Entity main, Entity other, BlockPos cell, out bool sawMain, out bool sawOther, ref int rays)
        {
            sawMain = sawOther = false;
            if (bot == null || !bot.Alive || SleepsTill > 0) return false;
            Vec3d eye = EyeAt(bot.ServerPos.XYZ);
            bool seenMain = main != null && LineTo(eye, main, 0.85, ref rays);
            sawMain = seenMain;
            if (other != null)
            {
                if (seenMain && main != null && other.ServerPos.DistanceTo(main.ServerPos.XYZ) <= KillerNearR) sawOther = true;
                else sawOther = LineTo(eye, other, 0.85, ref rays);
                return seenMain || sawOther;
            }
            if (seenMain) return true;
            if (cell != null)
            {
                if (eye.DistanceTo(cell.X + 0.5, cell.Y + 0.5, cell.Z + 0.5) < 1.6) return true;
                rays++;
                if (SightClear(eye, new Vec3d(cell.X + 0.5, cell.Y + 0.6, cell.Z + 0.5))) return true;
                if (main != null) return false;
                rays++;
                return SightClear(eye, new Vec3d(cell.X + 0.5, cell.Y + 0.9, cell.Z + 0.5));
            }
            sawMain = main != null && LineTo(eye, main, 0.45, ref rays);
            return sawMain;
        }

        const double KillerNearR = 2.5;

        bool LineTo(Vec3d eye, Entity e, double frac, ref int rays)
        {
            Vec3d p = e.ServerPos.XYZ;
            if (eye.DistanceTo(p) < 1.6) return true;
            double h = e.SelectionBox != null ? Math.Max(0.2, e.SelectionBox.Y2) : 1.6;
            rays++;
            return SightClear(eye, p.AddCopy(0, h * frac, 0));
        }
    }
}
