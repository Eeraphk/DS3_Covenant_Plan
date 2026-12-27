using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace EmberAtlas
{
    // The gesture is a bonus on certain trades, never a separate payment.
    internal sealed class NestTrade
    {
        public const int Call=0x60000005, Bracelets=0x152f8b90, Helm=0x152f83c0, Thanks=0x40000209;
        public readonly Item[] Inputs;
        public readonly Item Reward;
        public readonly bool Bonus,Collectible;
        public readonly string Gate,Source,Caution;
        public readonly int Count;
        public bool Chime=>Reward.Id==0x4000020c;
        public string Cost=>Chime?"未强化圣铃":(Inputs[0].Kind=="武器"?"未强化":"")+
            string.Join("或",Inputs.Select(i=>i.Name));
        public string Result=>Reward.DisplayName+(Count>1?" ×"+Count:"");
        public string Pair=>Cost+" → "+Result;
        public NestTrade(Itinerary map,string[] row)
        {
            Item Lookup(string hex)=>map.Catalog.ById[Convert.ToInt32(hex,16)];
            Inputs=row[0].Split(',').Select(Lookup).ToArray();
            Reward=Lookup(row[1]);Count=int.Parse(row[2]);Bonus=row[3]=="1";
            Gate=row[4]=="-"?"":row[4];Source=row[5];Caution=row[6]=="-"?"":row[6];
            Collectible=map.Drops.TryGetValue(Reward.Id,out var drop) && drop.Gates.Contains("exchange");
            if(Count<1 || row[3]!="0" && !Bonus || Gate!="" && !map.Roads.ContainsKey(Gate) ||
                Inputs.Contains(Reward) || Inputs.Distinct().Count()!=Inputs.Length)
                throw new InvalidDataException("鸟巢交换资料有误 "+Reward.Name);
        }
    }

    internal sealed partial class Planner
    {
        bool UnsureInput(Item i)=>player!=null && (player.UnclearItems.Contains(i.Id) ||
            (i.Kind==Catalog.Extra || i.Kind=="特殊道具") && player.KeysUncertain || player.Uncertain.Contains(i.Kind));

        // Only the current character's physical inventory can skip a sourcing trip.
        // Seen, manual marks and evidence from another journey cannot pay a trade.
        public Item NestMaterial(NestTrade trade,int number)
        {
            if(number!=First || player==null) return null;
            return trade.Inputs.FirstOrDefault(i=>!UnsureInput(i) &&
                player.SupplyCounts.TryGetValue(i.Id,out var count) && count.Bag+count.Box>0);
        }

        public string NestStock(NestTrade trade,int number)
        {
            if(number!=First || player==null) return "";
            var input=NestMaterial(trade,number);
            if(input!=null)
            {
                var count=player.SupplyCounts[input.Id];
                string where=count.Bag>0?"背包 ×"+count.Bag:"仓库 ×"+count.Box+"，先取出";
                return trade.Inputs.Length>1?input.Name+" · "+where:where;
            }
            if(trade.Inputs.Any(UnsureInput)) return "库存待核对";
            if(trade.Inputs.Any(i=>i.Kind=="武器" && Held(i.Id))) return "另备未强化品";
            return "需准备";
        }

        string NextBone()=>JourneyFacts.Upgrades.Select(x=>x.key).Where(k=>k.StartsWith("b") && !Done(k))
            .OrderBy(k=>roads[k].Rank).FirstOrDefault(k=>Obstacle(k)=="");

        string[] NestGates(NestTrade trade)
        {
            string gate=trade.Gate;
            if(gate=="" || NestMaterial(trade,lap)!=null) return new[]{"exchange"};
            if(trade.Reward.Id==NestTrade.Helm && (Done("barracks") || PastEnd || Obstacle("firstback")!=""))
                gate="barracks";
            if(trade.Reward.Id==PorcineShield) gate=NextBone();
            return new[]{"exchange",gate};
        }

        // Visit when the first payment is available. Only a source shared by
        // the whole visit is a prerequisite for the nest itself.
        void OrderNest(int number,Dictionary<string,Step> actions)
        {
            var rewards=Steps.Where(s=>s.Lap==number && s.Item!=null && s.RewardGates.Contains("exchange")).ToList();
            if(rewards.Count==0) return;
            actions.TryGetValue("exchange",out var visit);
            foreach(var step in rewards)
            {
                if(!map.NestRewards.TryGetValue(step.Item.Id,out var trade)) continue;
                var source=step.Predecessors.Where(k=>k!="exchange" && actions.ContainsKey(k)).Select(k=>actions[k]).FirstOrDefault();
                if(source!=null) step.StageFire=source.StageFire==""?source.Where:source.StageFire;
                if(trade.Inputs[0].Kind!="武器" || NestMaterial(trade,number)!=null) continue;
                var material=Steps.FirstOrDefault(s=>s.Lap==number && s.Item==trade.Inputs[0] && (!s.Optional || step.Optional));
                if(material!=null)
                {
                    step.Order=Math.Max(step.Order,material.Order+1);
                    step.Predecessors=step.Predecessors.Concat(new[]{material.Key}).ToArray();
                }
            }
            // "Call Over" is checked after one eligible trade. Optional rewards
            // must not postpone the gesture in an achievement-only route.
            var call=rewards.FirstOrDefault(s=>s.Item.Id==NestTrade.Call);
            var pair=call==null?null:rewards.Where(s=>s.Optional==call.Optional &&
                map.NestRewards.TryGetValue(s.Item.Id,out var t) && t.Bonus)
                .OrderBy(s=>s.Order).ThenByDescending(s=>s.Item.Id==NestTrade.Bracelets).FirstOrDefault();
            if(visit!=null)
            {
                var goals=rewards.Where(s=>s.Optional==visit.Optional && (s!=call || pair==null))
                    .OrderBy(s=>s.Order).ToList();
                string Source(Step s)=>s.Predecessors.FirstOrDefault(k=>k!="exchange" && actions.ContainsKey(k));
                if(goals.Count>0 && goals.All(s=>Source(s)!=null))
                {
                    var first=goals[0];
                    string source=Source(first);
                    if(goals.All(s=>s.Predecessors.Contains(source)))
                        visit.Predecessors=visit.Predecessors.Concat(new[]{source}).ToArray();
                    visit.Order=Math.Max(visit.Order,first.Order);
                    visit.StageFire=first.StageFire;
                }
                foreach(var step in rewards) step.Order=Math.Max(step.Order,visit.Order+1);
            }
            if(pair!=null)
            {
                call.Order=pair.Order+1;
                call.StageFire=pair.StageFire;
                call.Predecessors=call.Predecessors.Concat(new[]{pair.Key}).ToArray();
            }
        }

        public IEnumerable<Step> NestGoals(int number)=>Steps.Where(s=>s.Lap==number &&
            s.Item!=null && s.RewardGates.Contains("exchange")).OrderBy(s=>s.Optional).ThenBy(s=>s.Order);

        public NestTrade CallTrade(Step call)=>map.NestRewards.Values.FirstOrDefault(t=>
            call.Predecessors.Contains(Step.For(t.Reward.Id)))??map.NestRewards[NestTrade.Bracelets];

        string CallAction(Step call)=>CallTrade(call).Pair+"。交换后在动作栏核对「呼叫」，无需另交材料。";

        string NestAction(Step visit)
        {
            var goals=NestGoals(visit.Lap).Where(s=>s.Optional==visit.Optional).ToArray();
            var first=goals.FirstOrDefault();
            var call=goals.FirstOrDefault(s=>s.Item.Id==NestTrade.Call);
            var trade=first==null?null:first==call?CallTrade(call):map.NestRewards[first.Item.Id];
            if(call!=null && CallTrade(call).Reward.Id==NestTrade.Bracelets &&
                !call.Predecessors.Contains(Step.For(NestTrade.Bracelets))) trade=CallTrade(call);
            string lead=trade==null?"":trade.Pair+(call!=null && trade.Bonus?"，附送动作「呼叫」":"")+"。";
            return lead+roads["exchange"].Body;
        }

        void DescribeTrade(Step step,NestTrade trade)
        {
            var held=NestMaterial(trade,step.Lap);
            string stock=NestStock(trade,step.Lap);
            string source=held==null?trade.Source:stock;
            if(held==null && trade.Reward.Id==PorcineShield)
            {
                var bone=step.RewardGates.FirstOrDefault(k=>k.StartsWith("b"));
                if(bone!=null) source=roads[bone].Fire+"附近，见「"+roads[bone].Title+"」";
            }
            if(held==null && stock!="" && stock!="需准备") source=stock+"。"+source;
            step.Action=trade.Pair+"。"+source+"。回祭祀场屋顶鸟巢，放置 1 件后拾取。";
            if(!step.Review) step.Warning=trade.Caution==""?"":trade.Caution+"。";
        }
    }
}
