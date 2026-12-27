using System;
using System.Linq;
using System.Collections.Generic;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void ScheduleTests(Itinerary map)
        {
            var db=map.Catalog;
            int ItemId(string name)=>db.Items.Single(i=>i.Name==name).Id;
            var c=new Character{Journey=3,HistoryReadable=true,Level=120};
            c.Facts.Dead.UnionWith(new[]{"gundyr","vordt"});
            c.Facts.Goods[0x400001ea]=5;
            foreach(var i in db.Items.Where(i=>i.Set!="白影" && i.Name!="银猫戒指" && i.Name!="郑重道谢"))
                c.Add(i.Id,"背包");
            var p=new HeroPlan{Goal=2,Ending="end",Dlc=0,Lap=3,Tracked=new List<int>{ItemId("郑重道谢")}};
            Planner Run(HeroPlan profile)=>new Planner(map,new Journal(),profile,c,db.Compare(c));
            var main=Run(p);
            Check(main.NextQuest()?.Node.Id=="heyselInv" && main.NextQuest().Rank==0,"guide selects the urgent mandatory invasion");
            p.Completed.Add("heyselInv");
            var locked=Run(p).NextQuest();
            Check(locked?.Node.Id=="tongue" && locked.Before?.Key=="sage","blocked offering follows the first outstanding prerequisite");
            p.Completed.Clear();
            Check(Run(new HeroPlan{Goal=2,Lap=3,Extras=true}).NextQuest()==null,"empty tracking has no next guide");
            var travel=QuestCalendar.Stages.SelectMany(pair=>Enumerable.Range(0,pair.Value.Length)
                .SelectMany(i=>main.Progress.Points(pair.Key,i))).ToArray();
            Check(travel.Select(pnt=>pnt.Name).OrderBy(s=>s).SequenceEqual(Tables.Read("fires",3)
                .Select(row=>row[2]).OrderBy(s=>s)),"each travel destination appears once");
            Check(!travel.Any(main.Progress.Lit),"boss proof does not claim a lit bonfire");
            Check(main.Progress.Column("游戏本体")==1 && main.Progress.Latest("游戏本体")=="冷冽谷的玻尔多" &&
                main.Progress.Column("环印城")==-1,"past rewards never advance this journey or DLC");
            foreach(var pair in QuestCalendar.Stages)
                for(int i=0;i<pair.Value.Length;i++)
                    Check(main.Progress.Points(pair.Key,i).Length>=1,"route milestones: "+pair.Value[i]);
            var fresh=new Character{Journey=3,HistoryReadable=true};
            fresh.Facts.Fires.UnionWith(new[]{"要塞外围","幽邃教堂","鸦村","环状墙内侧"});
            Planner Probe()=>new Planner(map,new Journal(),p,fresh,db.Compare(fresh));
            var proof=Probe().Progress;
            Check(proof.Column("游戏本体")==4 && proof.Latest("游戏本体")=="幽邃教堂" &&
                proof.Column("绘画世界")==1 && proof.Column("环印城")==2,"independent fire evidence per edition");
            Check(proof.Known(proof.Points("游戏本体",3).First())==null,"inferred access is not a confirmed checkpoint");
            fresh.HistoryReadable=false;
            Check(Probe().Progress.Column("游戏本体")==-1,"unreadable fire records do not pick a stage");
            p.Completed.Add("pontiff");
            Check(Probe().Progress.Column("游戏本体")==6,"manual confirmation advances route evidence");
            p.Completed.Remove("pontiff");
            p.Extras=true;
            var plus=Run(p);
            Check(plus.NextQuest()?.Node.Id=="heyselInv","urgent mandatory outranks earlier optional steps");
            QuestState Story(Planner route,string id)=>route.Stories.Single(q=>q.Story.Id==id);
            Check(plus.Steps.All(s=>s.Lap==3) && main.Steps.Select(s=>s.Identifier)
                .SequenceEqual(plus.Steps.Where(s=>!s.Optional).Select(s=>s.Identifier)),
                "optional branches do not displace the primary route or change its ending");
            Check(plus.Steps.Any(s=>s.Key=="paleSet" && s.Optional) &&
                !plus.Steps.Any(s=>s.Key=="wedding" || s.Key=="silver") &&
                Story(plus,"Q03").Spare && Story(plus,"Q14").Required && Story(plus,"Q15").Urgent,
                "Heysel first, compatible shade outfit, Sirris in backlog");
            const int unlistedArmor=0x10000000+99002999;
            Reader.Note(c,unlistedArmor,"背包");
            var withUnlisted=Run(p);
            Check(Story(withUnlisted,"Q15").Urgent && withUnlisted.Steps.Select(s=>s.Identifier)
                .SequenceEqual(plus.Steps.Select(s=>s.Identifier)),"unlisted armor preserves optional White Shadow and route order");
            c.Owned.Remove(unlistedArmor);
            c.SupplyCounts.Remove(unlistedArmor);
            Check(Story(plus,"Q01").Settled && !Story(plus,"Q01").Complete && !Story(plus,"Q01").Now &&
                !Story(plus,"Q01").Spare,"past rewards never complete a story or demand a replay");
            Check(Story(plus,"Q03").Status=="路线取舍" && Story(plus,"Q03").Conflict.Contains("海泽尔"),
                "planned offering does not imply lost access");
            p.Completed.Add("tongue");
            Check(Story(Run(p),"Q03").Status=="本轮已中断","confirmed contribution separated from a planned one");
            p.Completed.Remove("tongue");
            p.Deferred.Add("sirris");
            Check(Story(Run(p),"Q03").Status=="手动延后","manual deferral is separate from a choice");
            p.Deferred.Remove("sirris");
            var extra=Run(p.WithExtra("Q03"));
            Check(Story(extra,"Q03").Status=="已追加周目" && Story(extra,"Q03").Queued && extra.Steps.Any(s=>s.Lap==4 && s.Key=="silver") &&
                !extra.Steps.Any(s=>s.Lap>4) && p.ExtraJourneys.Count==0,"explicit additional journey preview is isolated");
            var replay=p.WithExtra("Q03");
            replay.Tracked=new List<int>{ItemId("银猫戒指")};
            var promoted=Story(Run(replay),"Q03");
            Check(promoted.Queued && promoted.Required && promoted.ThisRound && !promoted.Spare,
                "an existing replay cannot hide newly required work this cycle");
            p.Completed.Add("paleShop");
            Check(Story(Run(p),"Q15").Next.Id=="paleSoul","manual task advances without implying rewards");
            p.Completed.Clear();
            Check(plus.ShopSkipped && Story(plus,"Q15").Next.Id=="paleSoul" &&
                plus.Steps.All(x=>x.Key!="paleShop"),"no unnecessary shop checklist");
            var undecided=new Character{Journey=3,HistoryReadable=true};
            var open=new Planner(map,new Journal(),new HeroPlan{Goal=2,Lap=3},undecided,db.Compare(undecided));
            Check(Story(open,"Q15").Chain.Last().Id=="pale" && !Story(open,"Q15").Spare,
                "waiving shop review cannot imply hostility");
            Check(!map.Roads["yuria"].Body.Contains("买隆道尔") && !map.Roads["paleShop"].Body.Contains("先买"),
                "preview avoids unconditional purchase instructions");
            var buyer=new Character{Journey=3,HistoryReadable=true};
            buyer.Facts.Goods[0x400001ea]=5;
            var goals=new HeroPlan{Goal=2,Lap=3,Tracked=new List<int>{ItemId("黑剑"),ItemId("暗色伪装戒指")}};
            Planner Shop()=>new Planner(map,new Journal(),goals,buyer,db.Compare(buyer));
            Check(Shop().ShopNeeds=="隆道尔点字圣典、暗色伪装戒指","only missing current goals");
            buyer.Facts.Goods[0x40000861]=1;
            Check(Shop().ShopNeeds=="暗色伪装戒指","held tome is not requested");
            buyer.KeysUncertain=true;
            Check(Shop().ShopNeeds.Contains("圣典"),"uncertain key evidence is not proof");
            buyer.KeysUncertain=false;
            goals.Completed.AddRange(Shop().ShopConfirmations);
            Check(Shop().ShopConfirmed && Shop().Passed("paleShop"),"remember one review");
            goals.Completed.Clear();
            Check(!Shop().Passed("paleShop"),"undo resumes missing checkpoint");
            buyer.Facts.Goods.Clear();
            goals.Completed.Add("darkTomes");
            Check(!Shop().ShopNeeds.Contains("圣典"),"reported hand-in takes precedence");
            Check(plus.Limit(Story(plus,"Q06"),map.Roads["raid2"]).Label=="建议 · 进入伊鲁席尔地下监牢前",
                "Greirat names the full destination and trigger");
            var shade=Story(plus,"Q15");
            QuestLimit Due(string key)=>plus.Limit(shade,shade.FullChain.Single(n=>n.Id==key));
            Check(Due("paleInv").Kind==LimitKind.Hard && Due("paleInv").Fire=="要塞外围" &&
                Due("healSigil").Kind==LimitKind.Suggested && Due("paleShop").Kind==LimitKind.Branch &&
                Due("paleSet").Kind==LimitKind.None,"separate lockouts and recommendations");
            foreach(string edition in QuestCalendar.Stages.Keys)
            {
                var scale=new TravelScale(main,edition,190);
                foreach(var story in main.Stories)
                    foreach(var node in story.FullChain.Where(n=>QuestCalendar.EditionOf(story,n)==edition))
                    {
                        var limit=main.Limit(story,node);
                        if(scale.Place(node)<0 || limit.Kind!=LimitKind.None && scale.Deadline(limit)<0)
                            throw new Exception("Missing timeline location "+node.Id);
                    }
                Check(main.Stories.All(q=>{
                    var local=q.FullChain.Where(n=>scale.Place(n)>=0).ToArray();
                    var xs=scale.StoryCenters(local);
                    return xs.All(x=>x>=59 && x<=scale.Edges.Last()-59) &&
                        xs.Skip(1).Select((x,i)=>x-xs[i]).All(d=>d>=TravelScale.CardPitch-.1);
                }),edition+" story labels fit the ruler in story order");
                if(edition=="游戏本体")
                {
                    var chain=Story(plus,"Q14").FullChain;
                    Check(scale.Returns(chain,map.Roads["heysel"]) && !scale.Returns(chain,map.Roads["tongue"]),
                        "return to Farron after visiting Rosaria");
                }
                for(int i=0;i<scale.Groups.Length;i++)
                    for(int j=0;j<scale.Groups[i].Length;j++)
                    {
                        var u=scale.Center(i,j);
                        Check(scale.Locate(scale.Groups[i][j].Name,-1)==u && Math.Abs(scale.Units(scale.Pixels(u))-u)<.00001 &&
                            scale.Pixels(i+1)-scale.Pixels(i)>190,"linked fire scale "+scale.Groups[i][j].Name);
                    }
            }
            p.Deferred.Add("paleInv");
            var delayed=Run(p);
            Check(Story(delayed,"Q15").Missed && delayed.Steps.All(s=>s.Key!="healSigil"&&s.Lap==3),
                "delaying optional invasion does not leak healing or add a lap");
            p.Deferred.Clear();
            c.Facts.Uncertain.Add("watchers");
            Check(Story(Run(p),"Q15").Review,"uncertain cutoff asks for confirmation");
            p.Extras=false;
            Check(Run(p).NextQuest()?.Verify==true,"uncertain deadline requests verification");
            c.Facts.Uncertain.Clear();
            p.Extras=true;
            c.Facts.Dead.Add("watchers");
            p.Extras=false;
            var missedGuide=Run(p).NextQuest();
            Check(missedGuide?.Verify==true && missedGuide.Node.Id=="heysel","passed boss prompts a gesture check instead of summoning");
            p.Extras=true;
            var expired=Story(Run(p),"Q15");
            Check(expired.Review && !expired.Missed,"a past cutoff alone is not proof of failure");
            p.Completed.Add("paleInv");
            Check(Story(Run(p),"Q15").Next.Id=="pale2","verified first encounter supersedes old setup");
            var afterInvasion=Story(Run(p),"Q15");
            Check(afterInvasion.FullChain.Length==8 && afterInvasion.FullChain[0].Id=="yoel" &&
                afterInvasion.Chain.Length==3,"full branch retains prior stages even when the route skips setup");
            p.ExtraJourneys.Add("Q03");p.PinnedQuests.Add("Q20");p.ResetJourney();
            Check(!p.Completed.Any()&&!p.PinnedQuests.Any()&&!p.ExtraJourneys.Any()&&p.Tracked.Count==1,
                "quest notes are lap-local, item tracking survives");
            var data=new byte[91*1280+7];
            data[7+86762-111]=128;
            var facts=new JourneyFacts();facts.ReadEvents(data,7);
            Check(facts.StoryEvents.SetEquals(new[]{"ledo"}),"Ledo flag does not complete either nearby invasion");
            Check(map.Quests.All(q=>q.Chain.Length>=1 && q.Chain.Distinct().Count()==q.Chain.Length &&
                q.Chain.All(k=>map.Roads.ContainsKey(k))) &&
                map.Quests.Skip(31).SelectMany(q=>q.Chain).Distinct().Count()==6,"34 valid chains with separate DLC encounters");
            Check(map.Drops[ItemId("原素戒指")].Gates.Contains("roof") &&
                map.Drops[ItemId("呼叫")].Gates.Contains("exchange"),"roof pickups do not require trading");
        }
    }
}
