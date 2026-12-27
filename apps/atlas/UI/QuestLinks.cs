using System.Linq;
using System.Collections.Generic;
using System.Windows.Controls;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        string RouteKind(Step step)
        {
            if(step.Group!="支线" || step.Done || step.Deferred) return step.Group;
            // The solver also uses this group for access steps such as the small
            // banner, the Farron fires or reaching a roof to pick up a ring.
            if(step.Lap==plan.First && !assignedActions.Contains(step.Key) ||
                step.Lap!=plan.First && !itinerary.Calendar.HasAction(step.Key))
                return step.Main?"收集目标":"路线前置";
            return step.Optional?"可选支线":"必做支线";
        }

        readonly HashSet<string> assignedActions=new HashSet<string>();

        readonly Dictionary<CalendarBand,List<Step>> assignments=new Dictionary<CalendarBand,List<Step>>();
        void IndexQuestSteps()
        {
            assignments.Clear();
            assignedActions.Clear();
            foreach(var story in plan.Stories)
            {
                assignedActions.UnionWith(story.Focus.Select(n=>n.Id));
                foreach(var bar in Bands(story)) assignments[bar]=new List<Step>();
                foreach(var step in plan.Steps)
                {
                    var bar=RelatedBand(story,step);
                    if(bar!=null) assignments[bar].Add(step);
                }
            }
        }

        // Match the active branch. A common travel stop or boss is not a quest assignment.
        CalendarBand RelatedBand(QuestState story,Step step)
        {
            if(step.Lap!=plan.First && !(story.Queued && step.Lap==plan.AddedLap)) return null;
            if(step.Item==null)
            {
                if(step.Lap==plan.First)
                {
                    if(!story.Focus.Any(n=>n.Id==step.Key)) return null;
                }
                else if(step.Group!="支线" && step.Group!="结局" || !story.Chain.Any(n=>n.Id==step.Key)) return null;
                return Bands(story).Single(b=>b.Keys.Contains(step.Key));
            }
            if(!story.Story.Rewards.Contains(step.Item.Id)) return null;
            var bars=Bands(story);
            return bars.LastOrDefault(b=>b.Steps(story).Any(n=>step.RewardGates.Contains(n.Id)));
        }

        Road LinkedNode(QuestState story,CalendarBand bar,string identifier)
        {
            if(identifier==null) return null;
            var direct=story.FullChain.FirstOrDefault(n=>n.Id+"@"+plan.First==identifier);
            if(direct!=null) return direct;
            if(!assignments.TryGetValue(bar,out var steps)) return null;
            var step=steps.FirstOrDefault(x=>x.Identifier==identifier);
            return step==null?null:bar.Steps(story).LastOrDefault(n=>step.Key==n.Id || step.RewardGates.Contains(n.Id));
        }

        void LinkToStories(Step step)
        {
            foreach(var story in plan.Stories)
            {
                var bar=RelatedBand(story,step);
                if(bar==null) continue;
                string title=step.Lap==plan.First && story.ThisRound?
                    story.TitleFor(step.Optional?story.Focus:story.RequiredSteps):story.Story.Title;
                var button=ActionLink("查看支线 · "+title+"  →",true);
                button.Click+=(o,e)=>{
                    changingGuide=true;
                    edition=story.Story.Edition;stage=-1;
                    GuideSearch.Clear();
                    GuideScope.SelectedIndex=Current!=null && story.ThisRound && step.Lap==plan.First?
                        0:System.Array.IndexOf(FilterKeys,"planned");
                    changingGuide=false;
                    OpenBand(story,bar,step.Identifier);
                };
                LinkedActions.Children.Add(button);
            }
        }

        void LinkToRoute(QuestState story,CalendarBand bar)
        {
            var node=SelectedNode(story);
            int lap=FutureView(story)?plan.AddedLap:plan.First;
            var target=Bands(story).Where(b=>bar==null || b==bar).SelectMany(b=>assignments[b])
                .Where(step=>step.Lap==lap && (bar!=null && step.Identifier==linkedStep || node!=null && step.Key==node.Id))
                .OrderBy(step=>step.Identifier==linkedStep?0:1).FirstOrDefault();
            if(target==null) return;
            var button=ActionLink("定位周目规划 · "+target.Title+"  →",true);
            button.Content="定位周目规划   →";
            button.Click+=(o,e)=>{
                if(positions[1].Selection!=target.Identifier)
                {
                    trail.Push(positions[1]);
                    positions[1]=new Bookmark{Section=target.Lap.ToString(),Selection=target.Identifier};
                }
                Navigate(1);
            };
            LinkedActions.Children.Add(button);
        }
    }
}
