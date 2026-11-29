using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The body's eye in a fight, as a player's (23.11, the admin: the bear ran into the resident and never struck it - the
    /// body read the beast's attack timer and reach out of the game and stepped off at the last moment, which no player
    /// can). Now it sees what a player sees and as soon as he would:
    ///   - a swing is noticed by its start (the beast's attack begins: its animation), after a reaction delay; when the
    ///     blow lands is guessed from that start, not read from the beast's mind;
    ///   - a shot is seen in flight after the same delay; a leap - once the beast is off the ground, after it;
    ///   - the reach of a beast is judged by eye, a little off each fight.
    /// How quick and how true: the resident's own luck, 0.15…0.85 and the same for it every time (its number and name;
    /// 23.11, the admin: chance alone for now, not its past). claudebots/N/combat.json "skill" sets it instead (a stand).
    /// A skilled one reacts in 0.15 s and misjudges by a few centimetres, an unskilled one in 0.4 s and by half a block.
    /// No strength, speed, reach or health of it.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double SkillReadEvery = 60;
        const double SkillDefault = 0.5;
        const double SkillSpread = 0.35;        // own luck: 0.5 ± this
        const double SwingGuess = 0.5;          // s from a swing's start to its blow, as a player learns it
        const double SwingOver = 0.4;           // and after the blow: the swing spent

        sealed class SwingSight
        {
            public double Start, Noticed;
        }

        readonly Dictionary<long, SwingSight> swingsSeen = new Dictionary<long, SwingSight>();
        readonly Dictionary<long, double> shotsSeen = new Dictionary<long, double>();
        readonly Random eye = new Random();
        double combatSkill = SkillDefault, skillReadAt = -999;

        string SkillPath => Path.Combine(GamePaths.DataPath, "claudebots", def.Id.ToString(), "combat.json");

        /// <summary>How well this resident fights, read again every minute.</summary>
        internal double CombatSkill
        {
            get
            {
                if (Seconds - skillReadAt < SkillReadEvery) return combatSkill;
                skillReadAt = Seconds;
                try
                {
                    string path = SkillPath;
                    double value = OwnLuck();
                    if (File.Exists(path)) value = (double?)JObject.Parse(File.ReadAllText(path))["skill"] ?? value;
                    combatSkill = Math.Max(0.05, Math.Min(1, value));
                }
                catch (Exception) { }           // being written just now: as it was
                return combatSkill;
            }
        }

        /// <summary>The resident's own luck in a fight, the same every time (FNV of its number and name: .NET's string
        /// hash differs from run to run).</summary>
        double OwnLuck()
        {
            uint h = 2166136261;
            foreach (char c in def.Id + ":" + (def.Name ?? ""))
                h = (h ^ c) * 16777619;
            double u = (h % 10007) / 10006.0;           // 0…1, even
            return SkillDefault + (u * 2 - 1) * SkillSpread;
        }

        /// <summary>From seeing a thing to the body moving: 0.39 s unskilled … 0.14 s for a seasoned fighter, a little
        /// different each time.</summary>
        double ReactionDelay() => (0.42 - 0.3 * CombatSkill) * (0.8 + 0.4 * eye.NextDouble());

        /// <summary>Where a foe is as the body sees it: as it was this long ago (23.11, the admin: the bear chased a resident
        /// with a falx 12 s and never struck — the body read the beast's place 60 times a second with no delay and stepped
        /// off each time just before the beast's contact check, every 0.8 s; a player sees a beast close in late).</summary>
        double EyeLag() => 0.42 - 0.3 * CombatSkill;

        sealed class FoeSample
        {
            public double T;
            public Vec3d Pos, Motion;
            public float Yaw;
        }

        readonly Dictionary<long, List<FoeSample>> foeTrace = new Dictionary<long, List<FoeSample>>();

        /// <summary>The foe now, written down (each step of a fight); the trace keeps the last second.</summary>
        void TraceFoe(Entity foe)
        {
            List<FoeSample> trace;
            if (!foeTrace.TryGetValue(foe.EntityId, out trace))
            {
                if (foeTrace.Count > 32) foeTrace.Clear();
                foeTrace[foe.EntityId] = trace = new List<FoeSample>();
            }
            if (trace.Count > 0 && Seconds - trace[trace.Count - 1].T > 1) trace.Clear();     // lost from sight a while
            if (trace.Count > 0 && Seconds - trace[trace.Count - 1].T < 0.01) return;
            trace.Add(new FoeSample { T = Seconds, Pos = foe.ServerPos.XYZ, Motion = foe.ServerPos.Motion.Clone(), Yaw = foe.ServerPos.Yaw });
            while (trace.Count > 2 && Seconds - trace[1].T > 1) trace.RemoveAt(0);
        }

        /// <summary>The foe as the body has seen it: <see cref="EyeLag"/> ago (the oldest kept, just met).</summary>
        FoeSample SeenFoe(Entity foe)
        {
            TraceFoe(foe);
            List<FoeSample> trace = foeTrace[foe.EntityId];
            double at = Seconds - EyeLag();
            FoeSample seen = trace[0];
            foreach (FoeSample s in trace)
            {
                if (s.T > at) break;
                seen = s;
            }
            return seen;
        }

        /// <summary>A fight's misjudging of the beasts' reach, in blocks (±half a block unskilled).</summary>
        double NewJudge() => (eye.NextDouble() * 2 - 1) * 0.5 * (1 - CombatSkill);

        /// <summary>The swing of this foe at the body as the body sees it: null - none seen (yet).</summary>
        SwingSight SwingSeen(Entity foe)
        {
            if (ActiveMeleeAttack(foe) == null)
            {
                swingsSeen.Remove(foe.EntityId);
                return null;
            }
            SwingSight s;
            if (!swingsSeen.TryGetValue(foe.EntityId, out s))
            {
                if (swingsSeen.Count > 64) swingsSeen.Clear();
                swingsSeen[foe.EntityId] = s = new SwingSight { Start = Seconds, Noticed = Seconds + ReactionDelay() };
            }
            return s;
        }

        /// <summary>The foe swings at the body and the body has noticed it.</summary>
        bool SwingNoticed(Entity foe)
        {
            SwingSight s = SwingSeen(foe);
            return s != null && Seconds >= s.Noticed;
        }

        /// <summary>A shot in flight the body has had time to see.</summary>
        bool ShotNoticed(Entity shot)
        {
            double at;
            if (!shotsSeen.TryGetValue(shot.EntityId, out at))
            {
                if (shotsSeen.Count > 64) shotsSeen.Clear();
                shotsSeen[shot.EntityId] = at = Seconds + ReactionDelay();
            }
            return Seconds >= at;
        }

        /// <summary>The struck one is in the air: noticed after the delay (a wolf's leap).</summary>
        bool LeapNoticed(Fight f)
        {
            if (f.Foe.OnGround) { f.AirSince = -1; return false; }
            if (f.AirSince < 0) f.AirSince = Seconds + ReactionDelay();
            return Seconds >= f.AirSince;
        }
    }
}
