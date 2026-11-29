using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using Newtonsoft.Json.Linq;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>
    /// «Мобы на жителей» (the admin panel; bots.json hostileToBots): with the switch on a resident is a player to the
    /// world (22.11, the admin: as a player, through the character, nothing changed in the creatures; docs/player-body.md).
    ///   - its body's code becomes claudebot:player: the creatures' tasks know a player by the code's path "player", so
    ///     every one of them treats it so - goes for it, flees from it, wakes at it, throws at it;
    ///   - native/claudebot-world.dll (source: dev/world/WorldAsPlayer.cs; it needs VintagestoryLib and Harmony, which the
    ///     game's compiler does not give a mod's sources) tells the server where the bodies are, at the places where the
    ///     game asks for its players: who is thought for and moved, the world kept about them, spawning, block ticks,
    ///     rifts, storms. No place on the server, no line in the players' list.
    /// Off: the body's code is game:playerbot again and the world is told of no body - the game as it is without the mod.
    /// A body is always saved as game:playerbot (the library), so the mod may be rolled back at any moment.
    /// </summary>
    public partial class BotManager
    {
        internal bool HostileToBots = true;         // kept in the save and in bots.json, like hungerScale; on by default (28.11)

        static readonly AssetLocation PlayerBody = new AssetLocation("claudebot", "player");
        static readonly AssetLocation PlainBody = new AssetLocation("game", "playerbot");
        const string WorldLibrary = "claudebot-world.dll";

        Action<Entity[]> tellWorld;
        bool worldTried;
        bool toldBodies;
        string worldWhy;                    // why a resident cannot be a player to the world, or null

        void WorldStart()
        {
            worldTried = true;
            try
            {
                if (sapi.World.GetEntityType(PlayerBody) == null) throw new InvalidOperationException("no entity type " + PlayerBody + " (the mod's assets folder)");
                string path = Path.Combine(Mod.SourcePath, "native", WorldLibrary);
                if (!File.Exists(path)) throw new FileNotFoundException("no " + path);
                Type world = Assembly.LoadFrom(path).GetType("ClaudeBotWorld.WorldAsPlayer", true);
                world.GetMethod("Install").Invoke(null, new object[] { sapi });
                tellWorld = (Action<Entity[]>)Delegate.CreateDelegate(typeof(Action<Entity[]>), world.GetMethod("Update"));
                sapi.Logger.Notification("[ClaudeBot] residents can be players to the world (" + WorldLibrary + ")");
            }
            catch (Exception e)
            {
                Exception inner = e is TargetInvocationException && e.InnerException != null ? e.InnerException : e;
                worldWhy = inner.Message;
                Changed();                      // bots.json tells the panel (hostileWhy)
                sapi.Logger.Warning("[ClaudeBot] residents cannot be players to the world: " + inner.ToString().Replace("{", "{{").Replace("}", "}}"));
            }
        }

        /// <summary>20 times a second: each body's code by the switch, the world told where the bodies are.</summary>
        void AsPlayerTick()
        {
            if (!worldTried) WorldStart();
            bool on = HostileToBots && tellWorld != null;
            var bodies = new List<Entity>();
            foreach (ClaudeBotSystem b in All())
            {
                Entity body = b.InWorld || b.HasBody ? b.Body : null;
                if (body == null) continue;
                // (one lying dead keeps its world as a dead player does, not one dead for good)
                bool player = on && (b.InWorld || !b.DeadForGood);
                AssetLocation code = player ? PlayerBody : PlainBody;
                if (!code.Equals(body.Code)) body.Code = code.Clone();
                if (player) bodies.Add(body);
            }
            if (tellWorld == null || (!on && !toldBodies)) return;
            toldBodies = bodies.Count > 0;
            try
            {
                tellWorld(bodies.ToArray());
            }
            catch (Exception e)
            {
                // Once: the world is left as it is, the bodies get their own code at the next tick, the panel says why.
                worldWhy = e.Message;
                Action<Entity[]> tell = tellWorld;
                tellWorld = null;
                toldBodies = false;
                try { tell(new Entity[0]); } catch (Exception again) { worldWhy += "; " + again.Message; }
                sapi.Logger.Warning("[ClaudeBot] residents cannot be players to the world any more: " + worldWhy.Replace("{", "{{").Replace("}", "}}"));
                Changed();
            }
        }

        /// <summary>The manager's order "hostileToBots" (the admin panel's switch): value true/false.</summary>
        JObject HostileOrder(JObject o)
        {
            JToken v = o["value"];
            if (v == null || (v.Type != JTokenType.Boolean && !(v.Type == JTokenType.String && ((string)v == "true" || (string)v == "false"))))
                throw new TaskFail("hostileToBots value=true|false");
            bool value = v.Type == JTokenType.Boolean ? (bool)v : (string)v == "true";
            if (!worldTried) WorldStart();
            if (value && tellWorld == null) throw new TaskFail("hostileToBots: residents cannot be players to the world here: " + worldWhy);
            HostileToBots = value;
            AsPlayerTick();                 // at once, not at the next tick
            Changed();
            return new JObject
            {
                ["hostileToBots"] = HostileToBots,
                ["msg"] = HostileToBots ? "residents are players to the world: creatures treat them so, the game spawns about them"
                    : "residents are no players to the world: hostile creatures strike them only back"
            };
        }
    }
}
