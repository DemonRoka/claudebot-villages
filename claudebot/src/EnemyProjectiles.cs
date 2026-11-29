using System;
using System.Collections.Generic;
using Vintagestory.API.Common;
using Vintagestory.API.Common.Entities;
using Vintagestory.API.Server;
using Vintagestory.GameContent;

namespace ClaudeBot
{
    /// <summary>Gives hostile projectiles their normal server physics near residents in areas with no tracking client.</summary>
    public class EnemyProjectiles : ModSystem
    {
        const float Step = 1f / 30f;
        const int MaxStepsPerTick = 4;
        const int MaxFlights = 64;
        const int MaxFlightMs = 12000;
        const double ResidentRange = 32;

        sealed class Flight
        {
            public Entity Entity;
            public EntityBehaviorPassivePhysics Physics;
            public IProjectile Projectile;
            public long Until;
        }

        readonly List<Flight> flights = new List<Flight>();
        ICoreServerAPI sapi;
        BotManager manager;
        long ticker;
        float accumulated;

        public override bool ShouldLoad(EnumAppSide side) => side == EnumAppSide.Server;

        public override void StartServerSide(ICoreServerAPI api)
        {
            sapi = api;
            manager = api.ModLoader.GetModSystem<BotManager>();
            api.Event.OnEntitySpawn += OnSpawn;
            ticker = api.Event.RegisterGameTickListener(TickWatch.Watched("enemy projectiles", Tick), 1);
        }

        static bool NearResident(Entity entity, ClaudeBotSystem[] residents)
        {
            foreach (ClaudeBotSystem resident in residents)
            {
                Entity body = resident.Body;
                if (body != null && body.Alive && body.Pos.Dimension == entity.Pos.Dimension
                    && body.Pos.DistanceTo(entity.Pos) <= ResidentRange) return true;
            }
            return false;
        }

        void OnSpawn(Entity entity)
        {
            // The vanilla turret and throwing tasks both set FiredBy before SpawnEntity.
            if (flights.Count >= MaxFlights || !(entity is IProjectile projectile)) return;
            Entity shooter = projectile.FiredBy;
            if (!(shooter is EntityAgent) || shooter is EntityPlayer || shooter is EntityPlayerBot
                || !ClaudeBotSystem.IsHostile(shooter.Code?.Path ?? "")) return;
            var physics = entity.GetBehavior<EntityBehaviorPassivePhysics>();
            if (physics == null || manager == null || !NearResident(entity, manager.Bots)) return;
            flights.Add(new Flight { Entity = entity, Physics = physics, Projectile = projectile,
                Until = sapi.World.ElapsedMilliseconds + MaxFlightMs });
        }

        static bool InFlight(Flight flight)
        {
            Entity entity = flight.Entity;
            return entity.Alive && !entity.ShouldDespawn
                && !((flight.Projectile.Stuck || entity.OnGround) && entity.Pos.Motion.LengthSq() < 0.000001);
        }

        void Tick(float dt)
        {
            if (flights.Count == 0) { accumulated = 0; return; }
            accumulated = Math.Min(accumulated + dt, MaxStepsPerTick * Step);
            int steps = (int)(accumulated / Step);
            if (steps == 0) return;
            accumulated -= steps * Step;

            long now = sapi.World.ElapsedMilliseconds;
            ClaudeBotSystem[] residents = manager.Bots;
            for (int i = flights.Count - 1; i >= 0; i--)
            {
                Flight flight = flights[i];
                Entity entity = flight.Entity;
                if (now >= flight.Until || !InFlight(flight) || sapi.World.GetEntityById(entity.EntityId) != entity
                    || !NearResident(entity, residents))
                {
                    flights.RemoveAt(i);
                    continue;
                }
                if (entity.IsTracked != 0) continue;

                EnumEntityState state = entity.State;
                try
                {
                    // Passive physics skips inactive entities. The ordinary entity tick still runs on the server.
                    entity.State = EnumEntityState.Active;
                    for (int step = 0; step < steps && InFlight(flight); step++)
                    {
                        flight.Physics.OnPhysicsTick(Step);
                        flight.Physics.AfterPhysicsTick(Step);
                    }
                }
                catch (Exception error)
                {
                    sapi.Logger.Warning("[ClaudeBot] hostile projectile {0}: {1}", entity.EntityId, error.Message);
                    flights.RemoveAt(i);
                }
                finally
                {
                    if (entity.State == EnumEntityState.Active) entity.State = state;
                }
            }
        }

        public override void Dispose()
        {
            if (sapi != null)
            {
                sapi.Event.OnEntitySpawn -= OnSpawn;
                sapi.Event.UnregisterGameTickListener(ticker);
            }
            flights.Clear();
            base.Dispose();
        }
    }
}
