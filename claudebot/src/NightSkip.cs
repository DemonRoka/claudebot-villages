using System;
using System.IO;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    public partial class ClaudeBotSystem
    {
        double asleepTill = -1;     // the game's total hours this bot, lying in its bed or resting by a fire for the night, gets up
        BotJob asleepJob;

        /// <summary>The game's total hours at which this bot, asleep in a bed or by a fire for the night, gets up; -1 awake.</summary>
        internal double SleepsTill => InWorld && job != null && job == asleepJob ? asleepTill : -1;

        void FallAsleep(double till)
        {
            asleepTill = till;
            asleepJob = job;
        }

        void WakeUp()
        {
            asleepTill = -1;
            asleepJob = null;
        }
    }

    /// <summary>
    /// The night hurries by as when all the players sleep (the game's ModSleeping): at night (20–7 by the clock), when
    /// every bot in the world lies in its bed or rests by a fire till morning and no player is in the game awake. The
    /// same climb of the speed of time as the game's (400 a second, up to 17000 more), but never faster than reaching the
    /// first bot's waking in 2 s: it slows down as the morning comes, so nobody's morning is overshot. Everything that
    /// goes by the game's clock goes along: the bots' sleep and rest end at their hour, their hunger counts the game's
    /// seconds, their character's rest (mind.py) the game's hours; a fire burns by real time and is not eaten up.
    /// Players in the game and all asleep: the game hurries itself and this stands aside. claudebots/night-hurry-off: never.
    /// </summary>
    public class BotNightHurry : ModSystem
    {
        const string Modifier = "claudebot-sleep";
        const float MaxBoost = 17000f, BoostPerSecond = 400f;      // the game's own numbers (ModSleeping)
        const double NightFrom = 20.0, NightTill = 7.0;            // by the clock: only at night

        ICoreServerAPI sapi;
        BotManager mgr;
        float boost, applied;
        string why = "";
        bool hurrying, off;
        double offLook;

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            api.Event.ServerRunPhase(EnumServerRunPhase.RunGame, () =>
            {
                mgr = sapi.ModLoader.GetModSystem<BotManager>();
                sapi.World.Calendar?.RemoveTimeSpeedModifier(Modifier);     // one a save kept from a hurried night
                sapi.Event.RegisterGameTickListener(TickWatch.Watched("night skip", Tick), 200);
            });
        }

        void Tick(float dt)
        {
            IGameCalendar cal = sapi.World.Calendar;
            if (cal == null || mgr == null) return;
            if (sapi.World.ElapsedMilliseconds / 1000.0 >= offLook)
            {
                offLook = sapi.World.ElapsedMilliseconds / 1000.0 + 5;
                off = File.Exists(Path.Combine(GamePaths.DataPath, "claudebots", "night-hurry-off"));
            }
            double till;
            int asleep;
            string now = Reason(cal, out till, out asleep);
            if (now == null)
            {
                double left = (till - cal.TotalHours) * 3600.0;         // game seconds to the first waking
                float mul = cal.CalendarSpeedMul > 0 ? cal.CalendarSpeedMul : 0.5f;
                float baseSpeed = cal.SpeedOfTime - applied;
                float cap = (float)Math.Max(0.0, left / (2.0 * mul) - baseSpeed);
                boost = Math.Min(Math.Min(boost + BoostPerSecond * dt, MaxBoost), cap);
            }
            else boost = 0;
            if ((int)boost != (int)applied)
            {
                applied = (int)boost;
                cal.SetTimeSpeedModifier(Modifier, applied);
            }
            if (now == null && !hurrying)
            {
                hurrying = true;
                why = "";
                sapi.Logger.Notification("[ClaudeBot] night: all " + asleep + " bot(s) asleep and nobody awake in the game at "
                    + Clock(cal.HourOfDay) + ": time hurries as when players sleep, till " + Clock(cal.HourOfDay + till - cal.TotalHours));
            }
            else if (now != null && hurrying)
            {
                hurrying = false;
                why = now;
                sapi.Logger.Notification("[ClaudeBot] night: time goes as usual again at " + Clock(cal.HourOfDay) + ": " + now);
            }
            else if (now != null && now != why && asleep > 0)
            {
                why = now;
                sapi.Logger.Notification("[ClaudeBot] night: " + asleep + " bot(s) asleep, the night does not hurry: " + now);
            }
        }

        /// <summary>Why the night may not hurry now, or null (it may, till `till`: the first waking or 7 o'clock).</summary>
        string Reason(IGameCalendar cal, out double till, out int asleep)
        {
            till = 0;
            asleep = 0;
            double h = cal.HourOfDay;
            bool night = h >= NightFrom || h < NightTill;
            string up = null;
            double first = double.MaxValue;
            foreach (ClaudeBotSystem b in mgr.Bots)
            {
                // Free of the night (BotDef.NightFree: up as it likes, a watchman, one its agent keeps up): it neither holds
                // the hurried night back nor counts as asleep.
                if (!b.InWorld || b.Def.Removing || b.Def.NightFree) continue;
                double t = b.SleepsTill;
                if (t <= 0)
                {
                    if (up == null) up = b.Def.Name + " is up";
                    continue;
                }
                asleep++;
                first = Math.Min(first, t);
            }
            if (!night) return "day";
            if (off) return "turned off (claudebots/night-hurry-off)";
            if (asleep == 0) return "no bot asleep";
            if (up != null) return up;
            int sleepers = 0;
            foreach (IPlayer ip in sapi.World.AllOnlinePlayers)
            {
                var p = ip as IServerPlayer;
                if (p == null || p.WorldData == null || p.WorldData.CurrentGameMode == EnumGameMode.Spectator) continue;
                if (p.ConnectionState != EnumClientState.Playing) return p.PlayerName + " is coming into the game";
                var tired = p.Entity?.GetBehavior<EntityBehaviorTiredness>();
                if (tired != null && tired.IsSleeping) sleepers++;
                else return p.PlayerName + " is in the game awake";
            }
            if (sleepers > 0) return "the players sleep too: the game hurries the night itself";
            var storms = sapi.ModLoader.GetModSystem<SystemTemporalStability>();
            int stormSleep;
            int.TryParse(sapi.World.Config.GetString("temporalStormSleeping", "0"), out stormSleep);
            if (storms != null && storms.StormStrength > 0 && stormSleep == 0) return "a temporal storm";
            double end = cal.TotalHours + (h >= NightFrom ? 24.0 - h + NightTill : NightTill - h);
            till = Math.Min(first, end);
            if (till <= cal.TotalHours) return "morning";
            return null;
        }

        static string Clock(double h)
        {
            h = (((h + 1 / 120.0) % 24.0) + 24.0) % 24.0;      // to the nearest minute (6 o'clock, not 05:59)
            return ((int)h).ToString("00") + ":" + ((int)((h - Math.Floor(h)) * 60)).ToString("00");
        }
    }
}
