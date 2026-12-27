using System;
using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void NestTests(Itinerary map)
        {
            var db=map.Catalog;
            var bird=map.Quests.Single(q=>q.Id=="Q22");
            var shop=map.Quests.Single(q=>q.Id=="Q06");
            const int standard=0x1470c7a0,staff=0x00c795c0,shield=0x0142e040,pig=0x01448df0,urn=0x4000012c;
            Check(bird.Rewards.Count==13 && bird.Rewards.Contains(NestTrade.Helm) && !bird.Rewards.Contains(standard) &&
                shop.Rewards.Contains(standard) && !shop.Rewards.Contains(NestTrade.Helm) &&
                db.Items.Select(i=>i.DisplayName).Distinct().Count()==934,"same-name helms stay with their own quest and set");
            Check(new[]{standard,NestTrade.Helm}.All(id=>new Filter{Query=db.ById[id].DisplayName}
                .Apply(db.Compare(null)).Single().Item.Id==id),"displayed helm names find their own set");
            Check(map.NestRewards.Count==12 && map.Nest.Count(t=>!t.Collectible)==11 &&
                map.Nest.Count(t=>t.Collectible && t.Bonus)==8 &&
                !map.NestRewards.ContainsKey(NestTrade.Call) &&
                map.Nest.Single(t=>t.Inputs[0].Name=="雅帆琳").Count==3,"gesture bonus and reference trades are not separate payments");
            var expected=new[]{"返回骨片 → 铁臂套","雷壶 → 铁头盔（太阳套装）","杰克的酒 → 太阳纹铠甲","巨人树种子 → 铁腿甲",
                "未强化托钵杖 → 太阳纹盾","不死人遗骨 → 隶兽盾","枷锁脊椎骨 → 鲁卡提耶面具","诱敌头盖骨 → 人脸“你好啊”",
                "秘藏的祝福 → 人脸“谢谢你”","女神的祝福 → 人脸“不错啊！”","丧失石 → 人脸“很抱歉”","未强化圣铃 → 人脸“救命啊！”"};
            Check(bird.Rewards.SetEquals(map.NestRewards.Keys.Append(NestTrade.Call)) &&
                new HashSet<string>(expected).SetEquals(map.NestRewards.Values.Select(t=>t.Pair)),"all twelve collectible exchanges match the reference");
            int[] Links(int id)
            {
                var item=db.ById[id];
                return map.GuideLinks(item,item.Guide).Select(l=>l.target.Id).ToArray();
            }
            Check(map.NestRewards.Values.All(t=>Links(t.Reward.Id).Contains(t.Inputs[0].Id)) &&
                Links(NestTrade.Call).Contains(0x4000015e) && Links(standard).Length==0,
                "every nest reward links to its own payment in the guide");
            var souls=map.Drops.Values.Where(d=>d.Soul!=0).ToList();
            Check(souls.Count==48 && souls.All(d=>Links(d.Item.Id).Where(id=>db.ById[id].Group=="特殊灵魂").SequenceEqual(new[]{d.Soul})),
                "all 48 soul transpositions link the exact soul including stray demon and old demon king");
            Check(Offering.All.All(o=>o.Last.Append(o.First).All(id=>Links(id).Contains(o.Material))),
                "all 15 covenant rewards link to their own offering");
            Check(!map.GuideLinks(db.ById[standard],"返回祭祀场，查看解咒石碑和铁头盔。").Any() &&
                Links(0x005fac30).SequenceEqual(new[]{0x005f8520,0x005fd340}),"skip ambiguous text and preserve both sword materials");
            int references=0;
            foreach(var item in db.ById.Values)
            foreach(var text in new[]{item.Guide,item.Caution})
            {
                int end=0;
                foreach(var reference in map.GuideLinks(item,text))
                {
                    var target=reference.target;
                    if(reference.start<end || item==target || text.Substring(reference.start,target.Name.Length)!=target.Name)
                        throw new Exception("Invalid inline item link on "+item.Name);
                    references++;
                    end=reference.start+target.Name.Length;
                }
            }
            Check(references>100,references+" non-overlapping material links across all 1146 articles");

            Character Fresh()=>new Character{Journey=3,HistoryReadable=true};
            var player=Fresh();
            HeroPlan Track(params int[] ids)=>new HeroPlan{Lap=3,Goal=2,Tracked=ids.ToList()};
            Planner Run(HeroPlan profile)=>new Planner(map,new Journal(),profile,player,db.Compare(player));
            Step Goal(Planner p,int id)=>p.Steps.Single(s=>s.Item?.Id==id);
            Step Stop(Planner p)=>p.Steps.Single(s=>s.Key=="exchange");
            var call=Run(Track(NestTrade.Call));
            Check(Stop(call).Action.Contains("返回骨片 → 铁臂套") && call.NestGoals(3).Count()==1 &&
                Goal(call,NestTrade.Call).Action.Contains("无需另交"),"gesture only has one easy payment and no extra collection goals");
            var both=Run(Track(shield,staff,NestTrade.Call));
            Check(Stop(both).Predecessors.Contains("wyvern") && Goal(both,staff).Order<Stop(both).Order &&
                Stop(both).Order<Goal(both,shield).Order && Goal(both,shield).Order<Goal(both,NestTrade.Call).Order &&
                Goal(both,NestTrade.Call).Action.Contains("托钵杖") && !Stop(both).Action.Contains("返回骨片"),
                "collect a staff before the shield and reuse that trade for Call Over");
            var mixed=Run(Track(shield,NestTrade.Thanks));
            Check(Stop(mixed).Order>mixed.Steps.Single(s=>s.Key=="wolf").Order &&
                Stop(mixed).Order<Goal(mixed,NestTrade.Thanks).Order && Stop(mixed).Action.Contains("秘藏的祝福") &&
                Goal(mixed,shield).Order>mixed.Steps.Single(s=>s.Key=="wyvern").Order,
                "a mixed visit waits for the earliest of the missing materials and leaves later trades for later");
            var h=Track(shield);h.Manual.Add(staff);
            Check(Stop(Run(h)).Predecessors.Contains("wyvern"),"recording a staff cannot pay for the shield");
            Reader.Note(player,staff+1,"背包");
            var staffTrade=map.NestRewards[shield];
            var plus=Run(h);
            Check(Stop(plus).Predecessors.Contains("wyvern") && plus.NestStock(staffTrade,3).Contains("另备未强化"),
                "reinforced staff does not qualify");
            Reader.Note(player,staff,"仓库",2);
            var stocked=Run(h);
            Check(!stocked.Steps.Any(s=>s.Key=="wyvern") && Goal(stocked,shield).Action.Contains("仓库 ×2，先取出") &&
                stocked.NestMaterial(staffTrade,4)==null,"exact unreinforced box quantity bypasses farming only for this lap");
            player.UnclearItems.Add(staff);
            Check(Run(h).NestStock(staffTrade,3)=="库存待核对" && Stop(Run(h)).Predecessors.Contains("wyvern"),
                "unreliable inventory cannot satisfy a trade");
            player=Fresh();
            h=Track(NestTrade.Helm);
            Check(Stop(Run(h)).Predecessors.Contains("firstback"),"missing urn has a source before the visit");
            Reader.Note(player,urn,"背包");
            var stockedHelm=Run(h);
            Check(!stockedHelm.Steps.Any(s=>s.Key=="firstback") && Goal(stockedHelm,NestTrade.Helm).Action.Contains("雷壶"),
                "an urn on hand does not require the thief");
            h.Completed.Add("exchange");
            Check(Run(h).NestGoals(3).Single().Item.Id==NestTrade.Helm && !Run(h).Has(NestTrade.Helm),
                "checking a nest visit never credits individual rewards");
            player=Fresh();
            player.Facts.EstusLevel=10;
            player.Facts.Picked.Add("b01");
            var bone=Run(Track(pig));
            var next=bone.Steps.Single(s=>s.Key.StartsWith("b") && s.Group=="强化");
            Check(next.Key!="b01" && next.Action.Contains("隶兽盾") && !next.Action.Contains("燃烧") &&
                Goal(bone,pig).Action.Contains(next.Title),"source an unused bone without telling the player to burn it");
            player.Facts.Picked.UnionWith(JourneyFacts.Upgrades.Where(x=>x.key.StartsWith("b")).Select(x=>x.key));
            Check(Goal(Run(Track(pig)),pig).Lap==4,"no spare bone after ten pickups moves the trade to a later lap");
            Reader.Note(player,0x4000085f,"贵重物品");
            Check(Goal(Run(Track(pig)),pig).Lap==3,"a confirmed spare in key goods is usable");
        }
    }
}
