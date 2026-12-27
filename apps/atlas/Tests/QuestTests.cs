using System.Collections.Generic;
using System.Linq;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void QuestTests(Itinerary map)
        {
            ScheduleTests(map);
            TimingTests(map);
            ReplanTests(map);
            QuestFollowups(map);
            OutingTests(map);
            EncounterTests(map);
            ShadeRouteTests(map);
            var white=map.Quests.Single(q=>q.Id=="Q15");
            Check(map.Quests.Count==34 && white.Title=="白色影子","34 workbook quests and Q15");
            var c=new Character{Journey=3,HistoryReadable=true};
            c.Facts.Goods[0x400001ea]=5;
            int ItemId(string name)=>map.Catalog.Items.Single(i=>i.Name==name).Id;
            Check(map.Quests.Where(q=>q.Rewards.Contains(ItemId("雷多大锤"))).Single().Title=="银骑士雷多" &&
                white.Rewards.Count==6,"separate NPC rewards in a shared area");
            var p=new HeroPlan{Lap=3,Goal=2,Tracked=new List<int>{ItemId("微笑面具")}};
            List<Step> Route()=>new Planner(map,new Journal(),p,c,map.Catalog.Compare(c)).Steps.ToList();
            var path=Route();
            var stages=new[]{"paleSoul","healSigil","paleInv","pale2","paleSet"};
            Check(path.Where(s=>s.Lap==3 && s.Item==null && white.Includes(s)).Select(s=>s.Key).SequenceEqual(stages)
                && path.Single(s=>s.Key=="healSigil").Deadline=="watchers" &&
                path.Single(s=>s.Key=="pale2").Deadline=="pontiff","five sigils still require hostile prep and both deadlines");
            p.Ending="usurp";
            path=Route();
            Check(!path.Any(s=>s.Lap==3 && stages.Contains(s.Key)) && path.Any(s=>s.Lap==4 && s.Key=="healSigil"),
                "usurpation prevents hostile branch this lap");
            p.Ending="";
            p.Tracked.Add(ItemId("战前鞠躬"));
            path=Route();
            Check(path.Any(s=>s.Key=="pale" && s.Lap==3) && path.Single(s=>s.Key=="healSigil").Lap==4,
                "friendly summon gets a separate lap");
            p.Tracked.RemoveAt(1);
            p.Completed.Add("healSigil");
            path=Route();
            Check(!path.Any(s=>s.Key=="paleShop" || s.Key=="paleSoul" || s.Key=="healSigil") &&
                path.Any(s=>s.Key=="paleInv" && s.Lap==3),"already hostile skips healing");
            p.Completed.Clear();
            c.Facts.Dead.Add("watchers");
            path=Route();
            Check(path.Single(s=>s.Key=="healSigil").Lap==4 && !path.Any(s=>s.Lap==3 && stages.Contains(s.Key)),
                "missed first invasion defers the entire chain");
            p.Completed.Add("paleInv");
            path=Route();
            Check(path.Any(s=>s.Key=="pale2" && s.Lap==3) && !path.Any(s=>s.Key=="healSigil"),
                "first invasion confirmed before Watchers carries into Irithyll");
            c.Facts.Dead.Add("pontiff");
            Check(Route().Single(s=>s.Key=="paleInv").Lap==4,"missed second invasion repeats both next lap");
        }
    }
}
