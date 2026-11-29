using System;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Config;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// Permadeath (21.11, docs/permadeath-survival-audit.md P0-1, §8.3, §8.7): with the manager's switch on (the admin
    /// panel's «Пермасмерть»), a resident who dies stays dead. Its things fall where it died and lie there as the game
    /// leaves them («что упало, то упало»: nobody goes for them on purpose); no word in the general chat (only witnesses
    /// know — Witness.cs, docs/witnesses.md); the body lies where it fell and is never brought back, after a restart neither.
    /// claudebots/N/dead.json is the record (when, where, of what, by whom), written once and kept (relationships attach
    /// to it later); bots.json lists the dead apart («dead»), so every tool reading «bots» has them gone. Only the admin
    /// brings one back (the order «revive»): the record is kept as dead-&lt;time&gt;.json. With the switch off the dead stay
    /// dead until revived; the living come back after a death as ever.
    /// </summary>
    public partial class ClaudeBotSystem
    {
        internal string DeadPath => Path.Combine(GamePaths.DataPath, "claudebots", def.Id.ToString(), "dead.json");

        /// <summary>A body of it is in the world now, alive or dead.</summary>
        internal bool HasBody => bot != null;

        internal bool DeadForGood => def.Dead;

        JObject deathWitnesses;     // {seen_by, heard_by} of the last death (Witness.cs), for the record

        /// <summary>
        /// The death is for good: the switch is on (or it is dead already — a repeated death event). Writes dead.json
        /// once, marks the list, lets go of the world it kept loaded and tells the manager's events («died»).
        /// </summary>
        bool DiesForGood(DamageSource source, string thrown)
        {
            if (def.Dead) return true;
            if (mgr == null || !mgr.Permadeath) return false;
            def.Dead = true;
            JObject rec = DeathRecord(source);
            if (thrown != null) rec["thrown"] = thrown;
            try
            {
                string path = DeadPath;
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                if (!File.Exists(path))         // once: a repeated event or a restart never writes it again
                {
                    File.WriteAllText(path + ".tmp", rec.ToString(Formatting.Indented));
                    File.Move(path + ".tmp", path, true);
                }
            }
            catch (Exception e)
            {
                Log("cannot write dead.json: " + e.Message);
            }
            mgr.Changed();
            LetGoOfWorld();
            // The witnesses (Witness.cs, docs/witnesses.md) were told at the death; the record keeps their ids and the
            // killer; the manager's event carries it (the admin panel, the service).
            mgr.Died(this, rec);
            Log("died for good (permadeath): " + (string)rec["causeText"]);
            return true;
        }

        JObject DeathRecord(DamageSource source)
        {
            var rec = new JObject
            {
                ["bot"] = def.Id,
                ["name"] = botName,
                ["female"] = def.Female,
                ["t"] = Math.Round(Now(), 1),
                ["time"] = DateTime.UtcNow.ToString("o"),
            };
            try { rec["date"] = sapi.World.Calendar.PrettyDate(); } catch { }
            if (bot != null)
            {
                var at = bot.ServerPos.XYZ;
                rec["pos"] = new JArray(Math.Round(at.X, 1), Math.Round(at.Y, 1), Math.Round(at.Z, 1));
            }
            string causeText = "?";
            if (source != null)
            {
                rec["type"] = source.Type.ToString();
                rec["source"] = source.Source.ToString();
                causeText = source.Type == EnumDamageType.Hunger ? "голод"
                    : source.Type == EnumDamageType.Suffocation ? "удушье"
                    : source.Source == EnumDamageSource.Fall ? "падение"
                    : source.Source == EnumDamageSource.Drown ? "утонул" + G("", "а")
                    : source.Type == EnumDamageType.Fire ? "огонь"
                    : source.Source == EnumDamageSource.Entity || source.SourceEntity != null ? "убит" + G("", "а")
                    : source.Type.ToString();
                Entity killer = source.GetCauseEntity() ?? source.SourceEntity;
                if (killer != null)
                {
                    var k = new JObject { ["code"] = killer.Code?.ToShortString(), ["id"] = killer.EntityId, ["name"] = BotManager.NameOf(killer) };
                    if (killer is EntityPlayer ep && ep.Player != null) k["player"] = ep.Player.PlayerName;
                    else if (killer is EntityPlayerBot && killer.Attributes.GetString("claudebot") != null) k["resident"] = killer.Attributes.GetInt("claudebotId", 1);
                    rec["killer"] = k;
                    causeText += " (" + (k["player"] != null ? "игрок " + (string)k["player"] : (string)k["name"]) + ")";
                }
                if (source.SourceEntity != null && source.SourceEntity != killer) rec["weapon"] = source.SourceEntity.Code?.ToShortString();
            }
            rec["causeText"] = causeText;
            if (deathWitnesses != null)             // who saw it, who only heard it (Witness.cs; the others do not know)
            {
                rec["seen_by"] = deathWitnesses["seen_by"]?.DeepClone();
                rec["heard_by"] = deathWitnesses["heard_by"]?.DeepClone();
            }
            return rec;
        }

        /// <summary>The columns it kept loaded go: a dead body holds no world (its chunk unloads with no player near).</summary>
        void LetGoOfWorld()
        {
            foreach (long key in new System.Collections.Generic.List<long>(kept.Keys)) if (mgr.Let(key, this)) ReleaseColumn(key);
            kept.Clear();
            keptAt.Clear();
            keptCx = keptCz = int.MinValue;
        }

        /// <summary>
        /// The body appears (loaded with its chunk, a restart): a resident dead for good stays so. The save and the record
        /// disagree only after a crash rolled the world back: a dead body the list forgot is dead again by its record; a
        /// living body of a resident the list has dead (its chunk saved before the death) dies again, its things on the ground.
        /// </summary>
        void KeepDeadOnLoad()
        {
            if (bot == null) return;
            bool record = File.Exists(DeadPath);
            if (!bot.Alive && !def.Dead && record && mgr.Permadeath)
            {
                def.Dead = true;
                mgr.Changed();
                Log("a dead body with its dead.json: stays dead (the list was older than the death)");
            }
            else if (bot.Alive && def.Dead)
            {
                Log("alive in the world but dead in the list: dies again, its things on the ground");
                Entity e = bot;
                sapi.Event.RegisterCallback(dt =>
                {
                    if (bot != e || !e.Alive || !def.Dead) return;
                    DropEverything();
                    e.Die(EnumDespawnReason.Death, new DamageSource { Source = EnumDamageSource.Internal, Type = EnumDamageType.Hunger });
                }, 1000);
            }
            else if (bot.Alive && !def.Dead && record)
            {
                // The world went back to before the death (a crash): it lives; its record is kept aside, not lost.
                try { File.Move(DeadPath, Path.Combine(Path.GetDirectoryName(DeadPath), "dead-undone-" + DateTime.UtcNow.ToString("yyyyMMdd-HHmmss") + ".json")); }
                catch (Exception ex) { Log("dead.json aside: " + ex.Message); }
                Log("alive in the world with a dead.json: the world was older than the death; record set aside");
            }
            if (def.Dead) LetGoOfWorld();
        }

        /// <summary>The admin's «revive»: up again where a player comes back; the record kept as dead-&lt;time&gt;.json.</summary>
        internal string Revive()
        {
            if (!def.Dead) throw new TaskFail(botName + " is not dead");
            def.Dead = false;
            try
            {
                if (File.Exists(DeadPath))
                {
                    JObject rec;
                    try { rec = JObject.Parse(File.ReadAllText(DeadPath)); } catch { rec = new JObject(); }
                    rec["revived"] = Math.Round(Now(), 1);
                    string kept = Path.Combine(Path.GetDirectoryName(DeadPath), "dead-" + DateTime.UtcNow.ToString("yyyyMMdd-HHmmss") + ".json");
                    File.WriteAllText(kept, rec.ToString(Formatting.Indented));
                    File.Delete(DeadPath);
                }
            }
            catch (Exception e)
            {
                Log("revive: the record: " + e.Message);
            }
            mgr.Changed();
            Emit(Ev("bot", "msg", "the admin brings the bot back to life"));
            if (bot != null && !bot.Alive)
            {
                Respawn();
                return botName + " comes back to life where a player would";
            }
            if (bot != null) return botName + " is alive in the world already; no longer dead in the list";
            LoadAroundLastPos();    // its body comes in with its chunk and gets up (PrepareBody)
            return botName + " comes back as soon as its body loads; no body in a minute — place " + G("him", "her") + " from the panel";
        }
    }

    public partial class BotManager
    {
        /// <summary>A resident died for good: {"type": "died", …the record} in claudebots/events.jsonl (the service, the panel).</summary>
        internal void Died(ClaudeBotSystem b, JObject rec)
        {
            var e = (JObject)rec.DeepClone();
            e["type"] = "died";
            Emit(e);
        }
    }
}
