using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void RoutePatterns(Itinerary route)
        {
            var catalog=route.Catalog;
            int Id(string name)=>catalog.Items.Single(x=>x.Name==name).Id;
            var c=new Character{Name="行者",Level=32,Journey=1,HistoryReadable=true};
            var p=new HeroPlan{Goal=2,Lap=1};
            var account=new Journal();
            Planner Run()=>new Planner(route,account,p,c,catalog.Compare(c));
            Planner Follow(params string[] names)
            {
                p.Tracked=names.Select(Id).ToList();
                return Run();
            }
            var first=Follow("郑重道谢");
            Check(first.Steps.Last().Title=="郑重道谢" && first.Steps.All(x=>x.Group!="结局" && x.Key!="watchers") &&
                first.Steps.Any(x=>x.Key=="heysel" && x.Deadline=="watchers"),"single gesture stops before the deadline");
            c.Facts.Goods[0x4000084b]=1;
            Check(Run().Steps.Single(x=>x.Title=="郑重道谢").Lap==2,"unspent Cinders establish current Watchers defeat");
            c.Facts.Goods.Clear();
            p.Priority="heysel";p.Deferred.Add("heysel");
            var delayed=Follow("郑重道谢","银猫戒指");
            Check(delayed.Steps.Single(x=>x.Title=="银猫戒指").Lap==1 &&
                delayed.Steps.Single(x=>x.Title=="郑重道谢").Lap==2,"delayed Heysel releases Sirris on the same round");
            p.Deferred.Clear();p.Priority="";
            var bow=Follow("银猫戒指","幻肢戒指");
            Check(bow.Steps.FindIndex(x=>x.Title=="银猫戒指")<bow.Steps.FindIndex(x=>x.Key=="pledge") &&
                bow.Steps.All(x=>x.Key!="oath"),"no unnecessary Princes fight just to protect the ring");
            Check(Follow("拟态").Steps.All(x=>x.Group!="结局"),"one spell does not force a final ending");
            c.Facts.Fires.UnionWith(new[]{"法兰老狼","俘虏之塔"});
            Check(Follow("暗月誓约鞠躬","暗月戒指").Steps.Any(s=>s.Key=="wolf") &&
                Run().Steps.Any(s=>s.Key=="yorshka"),"bonfires do not imply NPC conversations");
            c.Facts.Fires.Clear();
            p.Completed.Add("heyselInv");p.Completed.Add("inf1");p.Completed.Add("forge");
            p.ResetJourney();
            Check(p.Completed.SequenceEqual(new[]{"inf1","forge"}),"permanent weapon checks survive next cycle");
            p.Completed.Clear();
            c.Facts.Dead.Add("tree");c.Facts.Dead.Add("vordt");
            c.Facts.Goods[route.Drops[Id("教宗左眼")].Soul]=1;
            var boss=Follow("教宗左眼","玻尔多大锤");
            Check(boss.Steps.Single(x=>x.Title=="教宗左眼").Lap==1 && boss.Steps.Single(x=>x.Title=="玻尔多大锤").Lap==2,
                "stocked soul is usable once, achievement reward first");
            c.Facts.Dead.Clear();c.Facts.Goods.Clear();
            p.Goal=0;
            account.Unlocked=route.Trophies.Select(x=>x.Id).ToList();
            Check(Run().Steps.Count==0,"all Steam entries confirmed leaves no achievement work");
            account.Unlocked.Clear();p.Goal=1;
            foreach(var item in catalog.Items) c.Add(item.Id,"背包");
            Check(Run().Steps.Count==0,"collected character has no forced branch");
            c.Owned.Clear();

            // Deterministic mixtures of NG level, selected ending, missing gates,
            // old victories, loaded characters and manual scheduling choices.
            var timer=Stopwatch.StartNew();
            var random=new Random(1996);
            var endings=new[]{"","usurp","end","link","over"};
            var choices=new[]{"","heysel","sirris"};
            var bosses=route.Trophies.Where(t=>t.Group=="首领").Select(t=>t.Id).ToArray();
            var picked=new[]{"wedding","heysel","silver","cinder","morion","tongue","twins","watchers","pilgrim","yoel","orbeck","well"};
            for(int trial=0;trial<60;trial++)
            {
                c=new Character{Journey=1+trial%3,HistoryReadable=trial%7!=0};
                p=new HeroPlan{Lap=c.Journey,Goal=trial/3%3,Dlc=trial%4,Extras=trial%5==1,
                    Ending=endings[trial%endings.Length],Priority=choices[trial/2%3]};
                foreach(string key in bosses.Take(random.Next(bosses.Length)))
                {
                    c.Facts.Victories.Add(key);
                    if(c.HistoryReadable) c.Facts.Dead.Add(key);
                }
                p.Deferred.Add(picked[trial%picked.Length]);
                foreach(var item in catalog.Items)
                {
                    if(random.Next(5)==0) p.Tracked.Add(item.Id);
                    if(random.Next(4)<2) c.Add(item.Id,"背包");
                    else if(random.Next(4)==0) p.Seen.Add(item.Id);
                }
                var result=Run();
                foreach(var story in result.Stories)
                {
                    route.Calendar.For(story.Story.Id,story.Chain);
                    if(story.Urgent && !story.ThisRound || story.Now && !story.ThisRound ||
                        story.ThisRound && (story.Next==null || !story.Active(story.Next) ||
                        (!p.Extras && !story.Required && !story.Tracked)) ||
                        story.Focus.Any(n=>result.Passed(n.Id) || result.Scheduled(n)==null) ||
                        story.Required && !story.Focus.Any(n=>!result.Scheduled(n).Optional))
                        throw new Exception("Scope "+trial+" "+story.Story.Id);
                }
                foreach(string edition in QuestCalendar.Stages.Keys)
                {
                    var scale=new TravelScale(result,edition,trial%2==0?190:238);
                    foreach(var story in result.Stories)
                    {
                        var local=story.FullChain.Where(n=>scale.Place(n)>=0).ToArray();
                        var centers=scale.StoryCenters(local);
                        for(int index=0;index<local.Length;index++)
                        {
                            Road n=local[index];
                            var tick=scale.At(scale.Stage(n));
                            double x=centers[index];
                            if(x-59<tick.Left || x+59>tick.Left+tick.Width ||
                                scale.At(scale.Units(x))!=tick || index>0 && x-centers[index-1]<TravelScale.CardPitch-.01)
                                throw new Exception("Alignment "+trial+" "+story.Story.Id+" "+n.Id+" after "+
                                    (index==0?"-":local[index-1].Id)+" "+string.Join(", ",local.Select(r=>
                                        r.Id+"="+result.Stage(r)+(result.Scheduled(r)==null?"?":"!"))));
                            var due=result.Limit(story,n);
                            if(due.Kind==LimitKind.None) continue;
                            var end=scale.Deadline(due);
                            if(end<0 || Math.Abs(scale.Pixels(scale.Units(x))-x)>.01 ||
                                due.Kind==LimitKind.Hard && scale.Pixels(end)<x-.01)
                                throw new Exception("Deadline "+trial+" "+story.Story.Id+" "+n.Id+" "+due.Event);
                        }
                    }
                }
                var placed=new HashSet<string>();
                foreach(var step in result.Steps)
                {
                    string warning=null;
                    if(step.Reason=="路线前置待核对") warning="unresolved";
                    if(step.Lap<p.Number || step.Item!=null && step.Item.Cycle>step.Lap) warning="wrong cycle";
                    if(!placed.Add(step.Identifier)) warning="duplicate";
                    if(step.Predecessors.Any(k=>!placed.Contains(k+"@"+step.Lap))) warning="missing prerequisite";
                    if(step.Deadline!="" && placed.Contains(step.Deadline+"@"+step.Lap)) warning="past deadline";
                    if(warning!=null) throw new Exception("Route "+trial+" "+step.Identifier+" "+warning);
                }
                foreach(var group in result.Steps.GroupBy(step=>step.Lap))
                {
                    bool Has(string k)=>group.Any(x=>x.Key==k);
                    if(group.Count(x=>x.Group=="结局")>1 || Has("pilgrim") && Has("saveAnri") ||
                       Has("heysel") && Has("silver") || (Has("paleInv") || Has("healSigil")) &&
                       (Has("usurp") || Has("wedding") || Has("pale") || Has("morion") || Has("duel")))
                        throw new Exception("Route "+trial+" conflicting branches, cycle "+group.Key);
                }
            }
            Console.WriteLine("60 plans: {0} ms",timer.ElapsedMilliseconds);
            Check(true,"60 deterministic combinations, no broken or incompatible branches");
            Check(true,"34 timelines in each plan: active scope, fire columns, sequence, card spacing and lockouts");
        }
    }
}
