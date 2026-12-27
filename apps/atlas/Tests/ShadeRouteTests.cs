using System;
using System.Linq;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static void ShadeRouteTests(Itinerary book)
        {
            int Id(string name)=>book.Catalog.Items.Single(i=>i.Name==name).Id;
            var c=new Character{Journey=3,HistoryReadable=true};
            c.Facts.Goods[0x400001ea]=5;
            var hero=new HeroPlan{Lap=3,Goal=1,Tracked=new[]{"微笑面具","战前鞠躬","傀儡钩爪"}.Select(Id).ToList()};
            Planner Run()=>new Planner(book,new Journal(),hero,c,book.Catalog.Compare(c));
            bool Risk(Step s)=>s.Key.StartsWith("shadeStart") || s.Key=="healSigil";
            bool Default(Planner p)=>!p.ShadeCombined && p.Steps.Any(s=>s.Key=="healSigil" && s.Lap==4)
                && !p.Steps.Any(s=>s.Key.StartsWith("shade"));
            var rewards=book.Quests.Single(q=>q.Id=="Q15").Rewards.ToList();
            var bow=Id("战前鞠躬");
            var all=book.Catalog.Items.Select(i=>i.Id).ToArray();
            Check(rewards.Count==6 && rewards.Contains(bow),"five pieces and a gesture control the Shade option");
            int visible=0;
            for(int mask=0;mask<(1<<rewards.Count);mask++)
            {
                var missing=rewards.Where((id,n)=>(mask & (1<<n))!=0).ToArray();
                hero.Seen=all.Except(missing).ToList();
                hero.Extras=(mask&1)!=0;
                bool show=Run().ShowShadeOption;
                if(show) visible++;
                if(show!=(missing.Contains(bow) && missing.Length>1))
                    throw new Exception("Shade option mismatch with remaining rewards "+string.Join(",",missing));
            }
            Check(visible==31,"only the 31 missing pairs among 64 Shade reward combinations show the option");
            hero.Extras=false;
            hero.Seen=all.Except(hero.Tracked).ToList();
            c.UnclearItems.Add(bow);
            Check(!Run().ShowShadeOption,"unverified gesture does not invite a trial");
            c.UnclearItems.Clear();
            hero.Manual.Add(bow);
            var equipment=Run();
            Check(!equipment.ShowShadeOption,"gesture marked as collected hides the opt-in");
            hero.TryShade=true;
            var stale=Run();
            Check(stale.ShowShadeOption && !stale.ShadeCombined &&
                stale.Steps.Select(s=>(s.Key,s.Lap)).SequenceEqual(equipment.Steps.Select(s=>(s.Key,s.Lap))),
                "an old opt-in stays cancellable without delaying the equipment-only route");
            hero.Manual.Clear();
            foreach(int mode in new[]{0,2})
            foreach(bool extras in new[]{false,true})
            {
                hero.Goal=mode;hero.Extras=extras;hero.TryShade=false;
                var plain=Run();
                hero.TryShade=true;
                var hidden=Run();
                Check(!hidden.ShowShadeOption && !hidden.ShadeSelected && !hidden.ShadeCombined && hero.TryShade &&
                    plain.Steps.Select(s=>(s.Key,s.Lap)).SequenceEqual(hidden.Steps.Select(s=>(s.Key,s.Lap))),
                    "stored opt-in never changes mode "+mode+", extras "+extras);
            }
            hero.Goal=1;hero.Extras=false;hero.TryShade=false;
            Check(Default(Run()),"Shade stays split by default");
            hero.TryShade=true;
            var route=Run();
            var story=route.Stories.Single(s=>s.Story.Id=="Q15");
            var actions=new[]{"shadeStart1","paleInv","shadePeace1","pale","shadeStart2","pale2","shadePeace2","paleSet"};
            Check(route.ShadeCombined && route.Steps.All(s=>s.Lap==3 && s.Key!="healSigil" && s.Key!="paleSoul") &&
                story.RequiredSteps.Select(n=>n.Id).SequenceEqual(actions) && story.RequiredSteps.All(n=>route.Purpose(n)!="") &&
                route.ShadeNote.Contains("尚未实测"),"explicit two-absolution route is reversible and fully attributed");
            Check(route.Scheduled(book.Roads["pale"]).Predecessors.Contains("shadePeace1") &&
                route.Scheduled(book.Roads["paleSet"]).Predecessors.Contains("shadePeace2") &&
                route.Scheduled(book.Roads["paleInv"]).Deadline=="watchers" &&
                route.Scheduled(book.Roads["pale2"]).Deadline=="pontiff","two recoveries precede summon and set");
            var bars=book.Calendar.For("Q15",story.FullChain);
            var scale=new TravelScale(route,"游戏本体",190);
            var xs=scale.StoryCenters(story.FullChain);
            Check(bars.Length==2 && story.FullChain.Select((n,i)=>i==0 || xs[i]-xs[i-1]>=TravelScale.CardPitch-.01).All(b=>b),
                "trial calendar keeps both areas and all cards in order");
            hero.Extras=true;
            Check(Run().Steps.Where(s=>!s.Optional).Select(s=>s.Key).SequenceEqual(route.Steps.Select(s=>s.Key)) &&
                !Run().Steps.Any(s=>s.Lap==3 && (s.Key=="healSigil" || s.Key=="saveAnri" || s.Key=="wedding")),
                "optional stories cannot insert an irreversible choice into the trial");
            hero.Extras=false;
            hero.Ending="usurp";
            Check(!Run().ShadeCombined && Run().Steps.Any(s=>s.Key=="usurp" && s.Lap==3) &&
                !Run().Steps.Any(s=>s.Lap==3 && Risk(s)),"protect explicit wedding and ending");
            hero.Ending="";c.KeysUncertain=true;
            Check(!Run().ShadeCombined && !Run().Steps.Any(s=>s.Lap==3 && Risk(s)),"unreliable sigils disable trial");
            c.KeysUncertain=false;
            hero.Deferred.Add("shadePeace1");
            Check(!Run().Steps.Any(s=>s.Lap==3 && Risk(s)),"deferred recovery cannot leave hostility behind");
            hero.Deferred.Clear();
            hero.Deferred.Add("manor");
            Check(!Run().ShadeCombined && !Run().Steps.Any(s=>s.Lap==3 && Risk(s)) &&
                Run().Steps.Any(s=>s.Lap==3 && s.Key=="pale"),"a blocked late area cannot force first hostility");
            hero.Deferred.Clear();
            foreach(string key in actions)
            {
                var current=Run();
                if(current.Steps.Any(s=>s.Lap==3 && s.Key=="healSigil") ||
                   current.Stories.Single(s=>s.Story.Id=="Q15").Next?.Id!=key)
                    throw new Exception("Shade progression "+key+" actual "+
                        string.Join(",",current.Stories.Single(s=>s.Story.Id=="Q15").RequiredSteps.Select(n=>n.Id)));
                hero.Completed.Add(key);
                if(key=="shadeStart1")
                {
                    hero.TryShade=false;
                    var paused=Run();
                    Check(paused.NeedsPeace && paused.ShadeNote.Contains("赎罪") && !paused.Steps.Any(s=>s.Lap==3 && Risk(s)),
                        "turning off mid-route retains the temporary status and recovery warning");
                    hero.TryShade=true;
                }
                if(key=="paleInv")
                {
                    hero.Goal=2;
                    var suspended=Run();
                    Check(!suspended.ShowShadeOption && suspended.NeedsPeace && suspended.ShadeRecovery.Contains("赎罪") &&
                        suspended.Steps.Any(s=>s.Key=="shadePeace1") && !suspended.Steps.Any(s=>s.Lap==3 && Risk(s)),
                        "leaving full collection keeps a recovery without starting another encounter");
                    var tracked=hero.Tracked;
                    hero.Tracked=new System.Collections.Generic.List<int>();
                    var empty=Run();
                    Check(empty.NeedsPeace && empty.Steps.Count==0 && empty.ShadeRecovery.Contains("赎罪"),
                        "zero targets retain recovery advice without adding a route");
                    hero.Tracked=tracked;hero.Goal=1;
                }
                if(key=="pale") c.Facts.Dead.Add("watchers");
            }
            Check(!Run().NeedsPeace && Run().Steps.All(s=>s.Item!=null) && !Run().Passed("healSigil"),
                "finished trial leaves only reward checks");
            hero.Completed.Remove("shadePeace2");
            Check(Run().NeedsPeace && Run().Steps.Any(s=>s.Key=="shadePeace2") && !Run().Steps.Any(s=>s.Key=="healSigil"),
                "undo second absolution restores the check");
            hero.Completed.Add("shadePeace2");hero.Completed.Remove("pale");
            var later=Run();
            Check(later.Steps.Single(s=>s.Key=="duel").StageFire==later.Stage(book.Roads["duel"]) &&
                later.Steps.All(s=>s.Lap==3 && s.Key!="paleInv" && s.Key!="pale2" && s.Key!="healSigil"),
                "after both recoveries summon at Pontiff without replaying encounters");
            c.Facts.Dead.Clear();hero.ResetJourney();
            Check(!hero.TryShade && Default(Run()),"new journey clears the trial option");
        }
    }
}
