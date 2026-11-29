using System;
using System.IO;
using System.Text;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Config;
using Vintagestory.API.MathTools;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// The body's senses for the soul (20.10.2026, docs/soul.md §5: «тело — чувства словами… глаза: что видно отсюда, честно,
    /// без рентгена»). Every ~5 s, not every state write, the bot feels where it stands and writes it into state.json:
    ///   senses{}: temp (°C of the place now, the game's climate), rain (0..1 falling on it; 0 under a roof), sheltered (a
    ///     roof over the eye: the rain map is above it — a roof, a crown, a cave), indoors (the game's own room round the eye:
    ///     RoomRegistry, no exit — or, a door open, a roof and walls within 10 m on 6 of 8 sides at eye height; a mine or a
    ///     cave counts too), light (the light level in the eye's cell now, block and sun light), daylight (0..1 the sun's
    ///     strength here), season (spring/summer/autumn/winter, by the game's calendar: the hemisphere by latitude),
    ///     hour (0..24), storm (a temporal storm on, or the game's «approaching» warning given), wet (swimming, or out in
    ///     rain a while — dries in a few minutes), nutrition (the five food groups of the game's hunger, 0..1 of the
    ///     saturation's maximum);
    ///   sight[]: what is in plain sight (Eyes.cs) — for a soul (or soul.json "sight": true) only.
    /// soul.json {"on": true} in claudebots/N/ (Python writes lastTurn and limited there too) is read every ~10 s: with it
    /// the body says no canned lines (a gesture instead, SoulMute) and tells the soul what it notices (Notices.cs).
    /// </summary>
    public partial class ClaudeBotSystem
    {
        const double SenseEvery = 5;            // s between two looks round
        const double SoulReadEvery = 10;        // s between two reads of soul.json

        JObject sensesNow;                      // senses{} of the last look
        JArray sightNow;                        // sight[] of the last look (null: not looked)
        double sensesNext = -1;
        double wetness;                         // 0..1: wet at 0.3 and over
        int senseFails;
        string indoorsHow = "";                 // why it is (not) indoors, for the senses order

        bool soulOn, soulSight;
        double soulReadAt = -100;

        string SoulPath => Path.Combine(GamePaths.DataPath, "claudebots", def.Id.ToString(), "soul.json");

        /// <summary>Whether this resident lives by its soul (claudebots/N/soul.json {"on": true}), read again every ~10 s.</summary>
        internal bool SoulOn
        {
            get
            {
                ReadSoul();
                return soulOn;
            }
        }

        void ReadSoul()
        {
            if (Seconds - soulReadAt < SoulReadEvery) return;
            soulReadAt = Seconds;
            bool on = false, sight = false;
            try
            {
                string f = SoulPath;
                if (File.Exists(f))
                {
                    JObject o = JObject.Parse(File.ReadAllText(f));
                    on = (bool?)o["on"] ?? false;
                    sight = (bool?)o["sight"] ?? false;
                }
            }
            catch (Exception)
            {
                return;             // being written just now (brains.py writes lastTurn there): as it was, read again later
            }
            if (on != soulOn) Log("soul " + (on ? "on: the body speaks no canned lines, tells what it notices" : "off"));
            soulOn = on;
            soulSight = on || sight;
        }

        /// <summary>
        /// A canned line of the body, for a resident with a soul: not said — a gesture instead (null: none); the event of
        /// what happened is in events.jsonl anyway and the soul answers in its own words. True: muted, say nothing.
        /// </summary>
        bool SoulMute(string gesture)
        {
            if (!SoulOn) return false;
            try
            {
                if (gesture != null && bot != null && bot.Alive) Emote(gesture, 1.5);
            }
            catch (Exception e)
            {
                SenseFail("gesture", e);
            }
            return true;
        }

        /// <summary>
        /// A fault in the senses, the eyes or the notices: written to the log at most once a minute a bot, and never past
        /// this bot — the others' ticks, the chat line, the state go on (every entry of Senses/Eyes/Notices catches its own).
        /// </summary>
        void SenseFail(string where, Exception e)
        {
            senseFails++;
            if (Seconds - senseFailLogAt < 60) return;
            senseFailLogAt = Seconds;
            sapi.Logger.Warning("[ClaudeBot] " + botName + ": senses (" + where + "), " + senseFails + " faults so far: " + e);
        }

        double senseFailLogAt = -100;

        /// <summary>Every second (TickSecond): the soul's flag, the notices, and every ~5 s a look round — each part on its own.</summary>
        void SensesTick()
        {
            try
            {
                ReadSoul();
                if (bot == null || !bot.Alive)
                {
                    sensesNow = null;
                    sightNow = null;
                    return;
                }
            }
            catch (Exception e)
            {
                SenseFail("soul", e);
                return;
            }
            if (soulOn)
            {
                try { NoticeTick(); }                   // arrivals, things dropped near, gathered notices (Notices.cs)
                catch (Exception e) { SenseFail("notices", e); }
            }
            else if (noticeGates.Count > 0)
            {
                try { GatesTick(); }                    // a resident without a soul: its village's gathered notices
                catch (Exception e) { SenseFail("notices", e); }
            }
            if (sensesNext < 0) sensesNext = Seconds + def.Id % 5;      // the bots look round in turn, not all at once
            if (Seconds < sensesNext) return;
            sensesNext = Seconds + SenseEvery;
            try { sensesNow = SensesJson(); }
            catch (Exception e) { SenseFail("senses", e); }
            try
            {
                if (soulSight) LookAbout(soulOn);
                else sightNow = null;
            }
            catch (Exception e)
            {
                SenseFail("sight", e);
            }
            try { SettleAround(bot.ServerPos.XYZ, 16); }    // the sticks and logs it knocked loose hang in the air no more
            catch (Exception e) { SenseFail("settle", e); }
        }

        JObject SensesJson()
        {
            IBlockAccessor ba = sapi.World.BlockAccessor;
            IGameCalendar cal = sapi.World.Calendar;
            Vec3d eye = EyeAt(bot.ServerPos.XYZ);
            var ep = new BlockPos((int)Math.Floor(eye.X), (int)Math.Floor(eye.Y), (int)Math.Floor(eye.Z), 0);
            var j = new JObject();
            ClimateCondition cc = null;
            try { cc = ba.GetClimateAt(ep, EnumGetClimateMode.NowValues); }
            catch (Exception) { }
            double temp = cc == null ? double.NaN : cc.Temperature;
            j["temp"] = double.IsNaN(temp) ? null : (JToken)Math.Round(temp, 1);
            bool sheltered = ba.GetRainMapHeightAt(ep.X, ep.Z) > ep.Y;
            double rain = 0;
            if (!sheltered)
            {
                var ws = sapi.ModLoader.GetModSystem<WeatherSystemBase>();
                if (ws != null)
                {
                    try { rain = GameMath.Clamp(ws.GetPrecipitation(eye), 0f, 1f); }
                    catch (Exception) { }
                }
            }
            j["rain"] = Math.Round(rain, 2);
            j["sheltered"] = sheltered;
            j["indoors"] = sheltered && Indoors(ep, eye);
            if (!sheltered) indoorsHow = "no roof over me";
            j["light"] = ba.GetLightLevel(ep, EnumLightLevelType.MaxTimeOfDayLight);
            j["daylight"] = Math.Round(GameMath.Clamp(cal.GetDayLightStrength(eye.X, eye.Z), 0f, 1f), 2);
            j["season"] = SeasonWord(cal.GetSeason(ep));
            j["hour"] = Math.Round(cal.HourOfDay, 2);
            j["storm"] = StormNear();
            // Wet: in the water at once; in rain or snow (snow less) by and by; dries in a few minutes, sooner under a roof.
            if (bot.Swimming) wetness = 1;
            else if (rain > 0.05) wetness = Math.Min(1, wetness + rain * (temp <= 0 ? 0.03 : 0.1));
            else wetness = Math.Max(0, wetness - (sheltered ? 0.05 : 0.03));
            j["wet"] = wetness >= 0.3;
            EntityBehaviorHunger h = Hunger;
            if (h != null && h.MaxSaturation > 0)
            {
                float max = h.MaxSaturation;
                j["nutrition"] = new JObject
                {
                    ["fruit"] = Math.Round(GameMath.Clamp(h.FruitLevel / max, 0f, 1f), 2),
                    ["vegetable"] = Math.Round(GameMath.Clamp(h.VegetableLevel / max, 0f, 1f), 2),
                    ["grain"] = Math.Round(GameMath.Clamp(h.GrainLevel / max, 0f, 1f), 2),
                    ["protein"] = Math.Round(GameMath.Clamp(h.ProteinLevel / max, 0f, 1f), 2),
                    ["dairy"] = Math.Round(GameMath.Clamp(h.DairyLevel / max, 0f, 1f), 2),
                };
            }
            return j;
        }

        /// <summary>
        /// Indoors (with a roof over the eye already): the game's own room round the eye (RoomRegistry, as a bed or a cellar
        /// sees it: walls, roof and a shut door, no exit); else — a door open, a cave mouth — walls within 10 m at eye
        /// height on at least 6 of 8 sides (lines of sight that end on something).
        /// </summary>
        bool Indoors(BlockPos eyeCell, Vec3d eye)
        {
            try
            {
                RoomRegistry rr = sapi.ModLoader.GetModSystem<RoomRegistry>();
                Room room = rr == null ? null : rr.GetRoomForPosition(eyeCell);
                if (room != null && room.ExitCount == 0)
                {
                    indoorsHow = "the game's room: walls and roof all round";
                    return true;
                }
            }
            catch (Exception)
            {
            }
            int walls = 0;
            for (int k = 0; k < 8; k++)
            {
                double a = k * Math.PI / 4;
                if (!SightClear(eye, eye.AddCopy(Math.Sin(a) * 10, 0, Math.Cos(a) * 10))) walls++;
            }
            indoorsHow = "a roof and walls on " + walls + " of 8 sides within 10 m";
            return walls >= 6;
        }

        static string SeasonWord(EnumSeason s)
        {
            switch (s)
            {
                case EnumSeason.Spring: return "spring";
                case EnumSeason.Summer: return "summer";
                case EnumSeason.Fall: return "autumn";
                default: return "winter";
            }
        }

        /// <summary>A temporal storm on, or coming: the game's «approaching» warning given (under 0.35 days) or «imminent».</summary>
        bool StormNear()
        {
            var stab = sapi.ModLoader.GetModSystem<SystemTemporalStability>();
            TemporalStormRunTimeData d = stab == null ? null : stab.StormData;
            if (d == null) return false;
            return d.nowStormActive || d.stormDayNotify == 0 || d.stormDayNotify == 1;
        }

        /// <summary>
        /// Order senses: what the body feels and sees now (looked afresh, sight too, soul or not) and the state of its
        /// notices: for testing.
        /// </summary>
        string SensesOrder(JObject o)
        {
            NeedBot();
            soulReadAt = -100;
            ReadSoul();
            sensesNow = SensesJson();
            LookAbout(false);
            sensesNext = Seconds + SenseEvery;
            var sb = new StringBuilder();
            sb.Append("soul ").Append(soulOn ? "on" : "off").Append(soulSight && !soulOn ? " (sight on)" : "").Append('\n');
            sb.Append("senses: ").Append(sensesNow.ToString(Newtonsoft.Json.Formatting.None)).Append('\n');
            sb.Append("  indoors: ").Append(indoorsHow).Append('\n');
            sb.Append("sight: ").Append(sightNow == null ? 0 : sightNow.Count).Append(" things; looked in ").Append(N(lookMs))
              .Append(" ms (").Append(lookRays).Append(" rays, ").Append(lookCells).Append(" cells on them, ").Append(lookSampled)
              .Append(" ground cells, ").Append(lookCands).Append(" candidates); on average ").Append(N(lookMsAvg)).Append(" ms\n");
            if (sightNow != null)
            {
                for (int i = 0; i < sightNow.Count; i++) sb.Append("  ").Append(i + 1).Append(". ").Append(sightNow[i].ToString(Newtonsoft.Json.Formatting.None)).Append('\n');
            }
            sb.Append(NoticesText());
            return sb.ToString().TrimEnd();
        }
    }
}
