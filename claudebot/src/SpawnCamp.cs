using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The death screen, as a player has it (25.11 «Проба» 19:44–19:56: a heavy temporal storm, nightmare drifters and
    /// shivers stood on both villages' spawn points; the residents came back every 10 s into them and died again within
    /// a second or two — one of them about 40 times in 11 minutes). A player chooses when to press «respawn»: one who has
    /// just been killed the moment they came back does not press it again at once, and in a temporal storm waits it out.
    /// No knowledge a player lacks: only its own deaths (when, where, by what) and the storm the game announces to all.
    ///   - killed by a creature in a raging storm: back in 30 s, not 10;
    ///   - killed again within 45 s of coming back and within 24 m of where it came back (the spawn is held): 30, 60, 120,
    ///     240 s in a row; in a raging storm — not before the storm is over (looked at every 10 s, at most 15 min);
    ///   - anything else: 10 s, as ever.
    /// The words of the death say how long it waits and why ("it comes back in N s" / "it waits for the storm to pass").
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double CampWithin = 45;           // s after coming back: a death this soon is the spawn's
        const double CampNear = 24;             // m from where it came back
        const double StormWaitLongest = 900;    // s: a storm waited out this long at most

        double revivedAt = -999;
        Vec3d revivedPos;
        int campDeaths;                         // deaths in a row at a held spawn
        double deadSince = -1;                  // the death waited out (Seconds), for the storm's longest wait
        bool waitStorm;                         // the next coming back waits for the storm's end

        /// <summary>The game's temporal storm is on now (not only announced).</summary>
        bool StormRaging()
        {
            try
            {
                var stab = sapi.ModLoader.GetModSystem<SystemTemporalStability>();
                TemporalStormRunTimeData d = stab == null ? null : stab.StormData;
                return d != null && d.nowStormActive;
            }
            catch (Exception) { return false; }
        }

        /// <summary>At the death (Body.cs OnEntityDeath): how many seconds before it comes back, and the words why.</summary>
        int DeathWait(DamageSource source, Vec3d at, out string why)
        {
            double now = Seconds;
            deadSince = now;
            waitStorm = false;
            Entity killer = source == null ? null : source.GetCauseEntity() ?? source.SourceEntity;     // (a shot: its shooter)
            bool creature = killer != null && !(killer is EntityPlayer) && !(killer is EntityPlayerBot);
            bool storm = StormRaging();
            bool camped = creature && revivedPos != null && now - revivedAt <= CampWithin && at != null && at.DistanceTo(revivedPos) <= CampNear;
            campDeaths = camped ? campDeaths + 1 : 0;
            why = null;
            if (camped && storm)
            {
                waitStorm = true;
                why = "killed again at once where it came back, in a temporal storm: it waits for the storm to pass (a check every 10 s, "
                    + (int)(StormWaitLongest / 60) + " min at most)";
                return 10;
            }
            if (camped)
            {
                int s = (int)Math.Min(240, 30 * Math.Pow(2, Math.Max(0, campDeaths - 1)));
                why = "killed again " + (int)(now - revivedAt) + " s after coming back, where it came back (" + campDeaths + " in a row): it waits " + s + " s";
                return s;
            }
            if (creature && storm)
            {
                why = "killed by " + killer.Code.ToShortString() + " in a temporal storm: it waits 30 s";
                return 30;
            }
            return 10;
        }

        /// <summary>From Respawn (Hunger.cs): still waiting — the storm on and not waited out too long. Calls back itself.</summary>
        bool RespawnHeld()
        {
            if (!waitStorm) return false;
            if (StormRaging() && Seconds - deadSince < StormWaitLongest)
            {
                sapi.Event.RegisterCallback(dt => Respawn(), 10000);
                return true;
            }
            waitStorm = false;
            return false;
        }

        /// <summary>From Respawn: where and when it came back (a death soon after and near is the held spawn's).</summary>
        void NoteRevived(Vec3d at)
        {
            revivedAt = Seconds;
            revivedPos = at == null ? null : at.Clone();
        }
    }
}
