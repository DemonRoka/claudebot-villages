using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;

namespace ClaudeBot
{
    /// <summary>
    /// A player striking the resident (docs/permadeath-survival-audit.md §8.6, decided 21.11). Always: the blow is told
    /// apart — on purpose (a second blow within 10 s, or one of a fifth of the body's health or more) or by chance (a stray
    /// blow, a player in creative or spectator mode never counts) — and the hurt event says so (Wounds.cs: player, deliberate).
    /// The body's reflex to it (claudebots/player-defense on): out of the attacker's way, towards the village and the
    /// neighbours; struck again up close while getting away — cornered — it fights back with what it carries (the one fight
    /// loop, Defense.cs FightSteps). Neighbours of the village come only on such a deliberate attack. The reflex is off by
    /// default: a fight with a player can only be tried with a real game client on a test server (§8.6 point 5).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double PlayerBlowWindow = 10;         // two blows of one player within this: on purpose
        const float PlayerBlowShare = 0.2f;         // one blow of this share of the body's most health: on purpose
        const double PlayerFleeKeep = 16;           // m between the body and the attacker: got away

        readonly Dictionary<long, List<double>> playerBlows = new Dictionary<long, List<double>>();
        EntityPlayer attacker;                      // the player who struck on purpose lately
        double attackerAt = -999;

        bool PlayerDefenseOn => WaryRules.On || FlagFiles.On("player-defense");     // (once every 2 s: FolderWatch.cs)

        /// <summary>A player who can be hurt and can hurt: in survival (or guest) mode, alive, in the world.</summary>
        static bool SurvivalPlayer(Entity e)
        {
            if (!(e is EntityPlayer ep) || !ep.Alive || ep.Player?.WorldData == null) return false;
            EnumGameMode mode = ep.Player.WorldData.CurrentGameMode;
            return mode == EnumGameMode.Survival || mode == EnumGameMode.Guest;
        }

        static string PlayerNameOf(Entity e) => (e as EntityPlayer)?.Player?.PlayerName ?? e?.Code?.Path ?? "?";

        /// <summary>From Wounds.cs Hurt: a player's blow; true when it was on purpose (then the body remembers the attacker).</summary>
        bool NotePlayerBlow(EntityPlayer ep, float dmg)
        {
            if (!SurvivalPlayer(ep)) return false;
            List<double> times;
            if (!playerBlows.TryGetValue(ep.EntityId, out times)) playerBlows[ep.EntityId] = times = new List<double>();
            times.Add(Seconds);
            times.RemoveAll(t => Seconds - t > PlayerBlowWindow);
            bool deliberate = times.Count >= 2 || dmg >= PlayerBlowShare * MaxHealthNow();
            if (!deliberate) return false;
            attacker = ep;
            attackerAt = Seconds;
            foeHit[ep.EntityId] = Seconds;          // the fight's Pressing sees the player's blows, as a creature's
            foes[ep.EntityId] = ep;
            return true;
        }

        /// <summary>The player who struck the body on purpose in the last few seconds, near and still able to: the reflex
        /// starts (DefendTick), or null.</summary>
        Entity AttackingPlayer()
        {
            if (attacker == null || Seconds - attackerAt > FoeFresh) return null;
            if (!SurvivalPlayer(attacker) || attacker.ServerPos.Dimension != bot.ServerPos.Dimension
                || attacker.ServerPos.DistanceTo(bot.ServerPos.XYZ) > HelpRange) { attacker = null; return null; }
            return attacker;
        }

        /// <summary>Where to run from the attacker: the nearest village centre or base when it is not past the attacker
        /// (farther from him than the body is now), then straight away from him and aslant.</summary>
        List<Vec3d> FlightPoints(Entity from)
        {
            var pts = new List<Vec3d>();
            Vec3d me = bot.ServerPos.XYZ, it = from.ServerPos.XYZ;
            double best = double.MaxValue;
            Vec3d home = null;
            foreach (double[] s in Settlements())
            {
                var p = new Vec3d(s[0] + 0.5, me.Y, s[1] + 0.5);
                double d = HorizDist(p, me);
                if (d < 4 || d > 200 || HorizDist(p, it) < HorizDist(me, it)) continue;
                if (d < best) { best = d; home = p; }
            }
            if (home != null) pts.Add(home);
            double dx = me.X - it.X, dz = me.Z - it.Z, len = Math.Sqrt(dx * dx + dz * dz);
            if (len < 0.1) { dx = 1; dz = 0; len = 1; }
            dx /= len;
            dz /= len;
            foreach (double a in new[] { 0.0, 0.6, -0.6, 1.2, -1.2 })
            {
                double cx = dx * Math.Cos(a) - dz * Math.Sin(a), cz = dx * Math.Sin(a) + dz * Math.Cos(a);
                pts.Add(new Vec3d(me.X + cx * (PlayerFleeKeep + 4), me.Y, me.Z + cz * (PlayerFleeKeep + 4)));
            }
            return pts;
        }

        /// <summary>The reflex: away from the player; struck again within reach while getting away (cornered, run down) — the
        /// fight, with what the body carries.</summary>
        IEnumerable<object> PlayerFlightSteps(Fight f)
        {
            Entity p = f.Foe;
            double fled = Seconds;
            int tries = 0;
            bool cornered = false;
            foreach (Vec3d to in FlightPoints(p))
            {
                if (!SurvivalPlayer(p)) { f.Result = "gone"; yield break; }
                if (p.ServerPos.DistanceTo(bot.ServerPos.XYZ) >= PlayerFleeKeep && Seconds - FoeLastHit(p.EntityId) > 4) { f.Result = "fled"; yield break; }
                if (Seconds - f.Start > 60 || ++tries > 4) break;
                IEnumerator<object> walk = WalkTo(to, 2, 20).GetEnumerator();
                while (true)
                {
                    try { if (!walk.MoveNext()) break; }
                    catch (TaskFail) { break; }
                    yield return walk.Current;
                    if (!SurvivalPlayer(p)) break;
                    double d = p.ServerPos.DistanceTo(bot.ServerPos.XYZ);
                    if (d >= PlayerFleeKeep && Seconds - FoeLastHit(p.EntityId) > 4) break;
                    // Struck again close by after the flight began: run down — no getting away on foot.
                    if (FoeLastHit(p.EntityId) > fled + 0.5 && d < 4) { cornered = true; break; }
                }
                walk.Dispose();
                FightLog("flight from " + f.FoeCode + ": now " + Math.Round(p.ServerPos.DistanceTo(bot.ServerPos.XYZ), 1) + " m" + (cornered ? ", cornered" : ""));
                if (cornered) break;
            }
            if (!SurvivalPlayer(p)) { f.Result = "gone"; yield break; }
            if (!cornered && (p.ServerPos.DistanceTo(bot.ServerPos.XYZ) >= PlayerFleeKeep || !Pressing(f, 4))) { f.Result = "fled"; yield break; }
            f.With = TakeBestWeapon();
            Emit(Ev("bot", "msg", "could not get away from " + f.FoeCode + ", who strikes me on purpose: I fight back with " + (f.With ?? "my bare hands")));
            foreach (object s in FightSteps(f)) yield return s;
        }
    }
}
