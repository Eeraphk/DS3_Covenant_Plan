using System;
using System.Collections.Generic;
using System.Linq;
using System.Web.Script.Serialization;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void OutingTests(Itinerary book)
        {
            var db=book.Catalog;
            var c=new Character{Journey=1,HistoryReadable=true};
            var h=new HeroPlan{Goal=1,Lap=1};
            Planner Run()=>new Planner(book,new Journal(),h,c,db.Compare(c));
            QuestState Thief(Planner p)=>p.Stories.Single(q=>q.Story.Id=="Q06");
            Step Get(Planner p,string key)=>p.Scheduled(book.Roads[key]);
            bool Ordered(Planner p,params string[] keys)=>p.Steps.Where(s=>s.Lap==p.First && keys.Contains(s.Key))
                .Select(s=>s.Key).SequenceEqual(keys);
            bool Trip(Planner p,string send,string boss,string back)=>Ordered(p,send,boss,back) &&
                Get(p,send).OutingBoss==boss && Get(p,back).OutingBoss==boss &&
                Get(p,boss).Predecessors.Contains(send) && Get(p,back).Predecessors.Contains(boss) &&
                Get(p,boss).Warning.Contains("葛雷瑞特") && p.DueBefore(Thief(p),book.Roads[send],boss);
            var fresh=Run();
            Check(Trip(fresh,"raid1","tree","raidBoss") && Trip(fresh,"raid2","pontiff","return2") &&
                Ordered(fresh,"raidBoss","firstback","raid2","pontiff","return2","kitchen","dungeon") &&
                Get(fresh,"raid3")==null,"two different concrete fights in a fresh collection route");
            h.Goal=0;h.Extras=true;
            var extras=Run();
            Check(Trip(extras,"raid1","tree","raidBoss") && Trip(extras,"raid2","pontiff","return2") &&
                Get(extras,"raid2").Optional && !Get(extras,"pontiff").Optional,
                "an optional outing reuses the primary fight without changing its ownership");
            h.Goal=2;h.Extras=false;
            h.Tracked.Add(db.Items.Single(i=>i.Name=="刺剑").Id);
            h.Deferred.Add("tree");
            Check(Trip(Run(),"raid1","sage","raidBoss"),"a deferred Greatwood is not reserved");
            h.Deferred.Clear();c.Facts.Dead.Add("tree");
            Check(Trip(Run(),"raid1","sage","raidBoss"),"a dead Greatwood is not reserved");
            c.Facts.Dead.Clear();c.Facts.Uncertain.Add("tree");
            Check(Trip(Run(),"raid1","sage","raidBoss"),"a conflicting boss record is not a safe reservation");
            c.Facts.Uncertain.Clear();c.Facts.Victories.Add("tree");
            var one=Run();
            Check(Trip(one,"raid1","tree","raidBoss"),"a previous journey's victory does not spend this boss");
            one.RecordOuting("raid1",true);h.Completed.Add("raid1");
            Check(Get(Run(),"raidBoss").Predecessors.SequenceEqual(new[]{"tree"}),"first outing keeps its reserved boss");
            c.Facts.Dead.Add("tree");
            var won=Run();
            Check(Get(won,"raidBoss").NewVictory=="tree" && Get(won,"sage")==null &&
                !won.Passed("firstback"),"first fight detected, still verify the actual shop");
            h.Completed.Remove("raid1");won.RecordOuting("raid1",false);
            Check(h.FirstOuting.Count==0 && Trip(Run(),"raid1","sage","raidBoss"),"undoing dispatch clears the old snapshot");
            h.Tracked.Clear();
            h.PinnedQuests.AddRange(new[]{"Q05","Q06","Q10"});
            h.Completed.AddRange(new[]{"firstback","cold","well","pontiff","aldrich"});
            var late=Run();
            Check(Trip(late,"raid2","oldking","return2") && Get(late,"raid1")==null &&
                late.Life(null,book.Roads["oldking"]).Due.Contains("进监牢前") &&
                late.Life(null,book.Roads["oldking"]).After.Contains("不能补救小偷") &&
                Ordered(late,"raid2","cuculus","oldking","cage") &&
                Ordered(late,"return2","kitchen","dungeon","cell","yhorm","onionEnd") &&
                late.Inferred("raid1") && !late.Passed("return2"),
                "late rescue moves the summon and post-fight loot, and never replays a confirmed first return");
            late.RecordOuting("raid2",true);h.Completed.Add("raid2");
            var serializer=new JavaScriptSerializer();
            h=serializer.Deserialize<HeroPlan>(serializer.Serialize(h));
            var sent=Run();
            Check(Get(sent,"return2").OutingBoss=="oldking" && !Thief(sent).CanConfirm(book.Roads["return2"]) &&
                !Get(sent,"oldking").Predecessors.Contains("raid2"),
                "reloading a sent outing waits for the same boss, not a second dispatch");
            h.Goal=1;
            Check(Get(Run(),"return2").OutingBoss=="oldking","switching to collection retains the same reservation");
            h.Goal=2;
            c.Facts.Dead.Add("oldking");
            var returned=Run();
            Check(Get(returned,"return2").NewVictory=="oldking" && Thief(returned).CanConfirm(book.Roads["return2"]) &&
                !returned.Passed("return2"),"a fresh kill unlocks the return check, never an inferred return");
            c.Facts.Dead.Remove("oldking");
            h.Completed.Add("dancer");
            var alternate=Run();
            Check(Get(alternate,"return2").NewVictory=="dancer" && !Get(alternate,"return2").Predecessors.Contains("oldking"),
                "another boss defeated after dispatch also releases the return check");
            h.Completed.Remove("dancer");h.SecondOuting.Clear();
            Check(Get(Run(),"return2").OutingBoss=="","a legacy dispatch does not demand an extra kill");
            h.Completed.Remove("raid2");h.Completed.Add("oldking");
            var none=Run();
            Check(Thief(none).PendingCheck(book.Roads["raid2"]) && Get(none,"raid2").Action.Contains("别派"),
                "no safe fight leaves a warning instead of directing the player into the dungeon");
            h.FirstOuting.Add("tree");h.SecondOuting.Add("oldking");
            h.ResetJourney();
            Check(h.FirstOuting.Count==0 && h.SecondOuting.Count==0 &&
                serializer.Deserialize<HeroPlan>("{}").IsValid(),"old profiles and new journeys need no snapshot migration");
            h.ExtraJourneys.Add("Q06");
            var appended=Run();
            var next=appended.Steps.Where(s=>s.Lap==appended.AddedLap).ToDictionary(s=>s.Key);
            Check(next["raidBoss"].OutingBoss!=next["return2"].OutingBoss &&
                next[next["raidBoss"].OutingBoss].Predecessors.Contains("raid1") &&
                next[next["return2"].OutingBoss].Predecessors.Contains("raid2"),
                "an appended journey allocates two fresh, independent fights");
            h=new HeroPlan{Goal=1,Lap=1};
            h.Completed.AddRange(new[]{"raid2","well","cold"});
            h.SecondOuting.Add("oldking");
            foreach(var item in db.Items) c.Add(item.Id,"背包");
            var paid=Run();
            Check(Get(paid,"return2")?.OutingBoss=="oldking" && Thief(paid).ThisRound &&
                Ordered(paid,"oldking","return2"),"collecting the last reward elsewhere cannot strand a dispatched thief");

            c=new Character{Journey=1,HistoryReadable=true};
            h=new HeroPlan{Goal=2,Lap=1};
            h.PinnedQuests.AddRange(new[]{"Q05","Q06","Q10"});
            var fights=new[]{"tree","sage","deacons","watchers","wolnir","oldking","pontiff","aldrich"};
            for(int mask=0;mask<(1<<fights.Length);mask++)
            {
                c.Facts.Dead.Clear();
                for(int i=0;i<fights.Length;i++) if((mask&(1<<i))!=0) c.Facts.Dead.Add(fights[i]);
                var plan=Run();
                var placed=new HashSet<string>();
                foreach(var s in plan.Steps.Where(s=>s.Lap==plan.First))
                    if(!s.Predecessors.All(placed.Contains) || !placed.Add(s.Key))
                        throw new Exception("Outing order "+mask+" at "+s.Key);
                var reserved=new HashSet<string>();
                foreach(var key in new[]{"raid1","raid2"})
                {
                    var dispatch=Get(plan,key);
                    string target=dispatch.OutingBoss;
                    if(target=="" ? !dispatch.Review : !reserved.Add(target) || plan.Passed(target) ||
                        !Trip(plan,key,target,key=="raid1"?"raidBoss":"return2"))
                        throw new Exception("Invalid reservation "+mask+" at "+key);
                }
            }
            var last=Run();
            Check(Trip(last,"raid1","yhorm","raidBoss") && Get(last,"raid2").Review &&
                !Get(last,"dungeon").Warning.Contains("小偷") &&
                !last.DueBefore(Thief(last),book.Roads["raid2"],"dungeon") &&
                Ordered(last,"dungeon","yhorm","firstback","raid2"),
                "256 boss combinations, including a late first outing without a safe second rescue");
            c.Facts.Dead.Clear();c.Facts.Goods[0x4000083f]=1;
            var ashes=Run();
            Check(Get(ashes,"raid1").Review && Get(ashes,"raid2").Review &&
                Get(ashes,"thief").Action.Contains("侍女") && Get(ashes,"raid1").OutingBoss=="" &&
                Get(ashes,"raid2").OutingBoss=="" && !ashes.Passed("return2"),
                "Greirat's ashes direct the player to the Handmaid and never reserve a boss");
            c.Facts.Goods.Clear();
            h=new HeroPlan{Lap=1,Goal=2};
            h.PinnedQuests.AddRange(new[]{"Q06","Q10"});
            h.Completed.AddRange(new[]{"firstback","well","cold","pontiff","aldrich","tree","cornyx","ruins","patches","trap"});
            var before=Run();
            Check(before.NextQuest()?.Node.Id=="raid2" &&
                !before.Stories.Single(s=>s.Story.Id=="Q10").CanConfirm(book.Roads["cuculus"]),
                "the next-step guide sends the thief before a time-limited summon at his reserved boss");
            before.RecordOuting("raid2",true);h.Completed.Add("raid2");
            var dispatched=Run();
            Check(dispatched.NextQuest()?.Node.Id=="cuculus" && Get(dispatched,"oldking").Predecessors.Contains("cuculus"),
                "after dispatch the guide releases the summon while the boss is still alive");
        }
    }
}
