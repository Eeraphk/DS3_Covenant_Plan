using System;
using System.Linq;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        sealed class Section
        {
            public string Key {get;set;}
            public string Title {get;set;}
            public string Number {get;set;}
            public string Hint {get;set;}="";
        }
        sealed class DeskLine
        {
            public string Key,Search;
            public Step Step;
            public Trophy Trophy;
            public QuestState Story;
            public string Progress {get;set;}
            public string Due {get;set;}
            public bool IsStory=>Story!=null;
            public Stock Stock {get;set;}
            public string Title {get;set;}
            public string Subtitle {get;set;}
            public string Tag {get;set;}
            public string Tone {get;set;}
            public Item Item {get;set;}
            public Geometry Icon {get;set;}
            public bool Locked=>Trophy!=null && Tag=="未解锁";
            public bool Unlocked=>Trophy!=null && Tag=="已解锁";
            public bool Strong=>Locked || Tag=="易错过" || Tag=="即将错过" || Tag=="当前必做" || Tag=="支线提醒";
            // Keep the item/category thumbnail on the left when a route has a warning.
            public Geometry TagMark=>Story!=null || Trophy!=null?null:
                Tag=="易错过" || Tag=="支线提醒"?WarningSign:Tag=="待核对"?QuestionSign:
                Tag=="已完成" || Tag=="已持有"?CheckSign:null;
        }
        string RoundTitle(int lap)
        {
            if(plan.UnknownLap) return lap==plan.First?"本轮待核对":"预览 · 第 "+lap+" 周目";
            if(plan.First>=8) return lap==plan.First?"本轮 · 8+":(lap==plan.First+1?"下一轮":"再过 "+(lap-plan.First)+" 轮");
            return "第 "+lap+" 周目";
        }
        int LapSelected=>int.TryParse(Position.Section,out int lap)?lap:plan.First;
        int ConfirmedCount()=>itinerary.Trophies.Count(plan.Confirmed);
        string EndingTitle(int lap)
        {
            if(plan.EmptyTracking) return "";
            if(lap==plan.First && hero.Ending=="over") return "本轮已结束";
            return plan.Steps.Concat(plan.History).FirstOrDefault(r=>r.Lap==lap && r.Group=="结局"&&!r.Deferred)?.Title??"";
        }
        bool DisplayRouteStep(Step r)=>!hero.Compact || !r.Transit || r.Main || r.Review;
        IEnumerable<Section> SectionList()
        {
            if(page==1)
            {
                foreach(var lap in plan.Steps.Select(x=>x.Lap).Concat(new[]{plan.First}).Distinct().OrderBy(v=>v))
                {
                    var steps=plan.Steps.Where(x=>x.Lap==lap && DisplayRouteStep(x));
                    string note=EndingTitle(lap);
                    if(note=="") note=steps.Any()?"补齐目标":lap==plan.First?"本轮无待办":"";
                    yield return new Section{Title=RoundTitle(lap),Key=lap.ToString(),Hint=note,Number=steps.Count().ToString()};
                }
                if(plan.Steps.Any(x=>x.Lap!=plan.First))
                    yield return new Section{Title="全部周目",Key="*",Number=plan.Steps.Count(DisplayRouteStep).ToString()};
            }
            else if(page==2)
            {
                foreach(string group in new[]{""}.Concat(itinerary.Trophies.Select(x=>x.Group).Distinct()))
                {
                    var list=itinerary.Trophies.Where(t=>group==""||t.Group==group);
                    yield return new Section{Key=group,Title=group==""?"全部":group,Number=list.Count(plan.Confirmed)+"/"+list.Count()};
                }
            }
            else if(page==3)
            {
                yield return new Section{Key="",Title="全部誓约",Number=stock.Count.ToString()};
                yield return new Section{Key="base",Title="游戏本体",Number="6"};
                yield return new Section{Key="dlc",Title="环印城",Number="1"};
            }
        }
        void UpdateDesk()
        {
            filling=true;
            FitHeader();
            deskDebounce.Stop();
            RailPane.Visibility=RowsPane.Visibility=VisibleIf(!CalendarVisible);
            GuideClose.Visibility=VisibleIf(CalendarVisible);
            Guide.Visibility=VisibleIf(CalendarVisible);
            Desk.Visibility=VisibleIf(!CalendarVisible || selectedBand!=null);
            if(CalendarVisible)
            {
                RenderCalendar();
                if(selectedBand==null) { filling=false;return; }
            }
            PlanFilters.Visibility=VisibleIf(page==1);
            AreaBox.Visibility=OptionsButton.Visibility=VisibleIf(page==1 && !InQuests);
            ScopeBox.Visibility=VisibleIf(!InQuests);
            QuestHead.Visibility=VisibleIf(InQuests);
            if(InQuests)
            {
                QuestRound.Text=Current==null?"支线预览":RoundTitle(plan.First);
                QuestStage.Text=StageTitle();
                QuestStage.ToolTip=QuestStage.Text;
            }
            OtherHead.Visibility=VisibleIf(page!=1 && !InQuests);
            Batch.Visibility=VisibleIf(page==2);
            FitStockRows();
            ConflictButton.Visibility=VisibleIf(page==1 && !InQuests && plan.Conflict);
            if(page==1)
            {
                var areas=new[]{ "全部区域" }.Concat(itinerary.Roads.Values.OrderBy(r=>r.Rank).Select(r=>r.Zone))
                    .Concat(catalog.Items.Select(i=>i.Zone)).Distinct().ToList();
                AreaBox.ItemsSource=areas;
                AreaBox.SelectedIndex=Math.Max(0,areas.IndexOf(Position.Area));
                GoalBox.ItemsSource=new[]{"全成就","全收集","指定追踪   "+(plan.TrackedItems+plan.TrackedStories)};
                GoalBox.ToolTip=hero.Goal==2?"追踪道具 "+plan.TrackedItems+" 件，手动追踪或追加的支线 "+plan.TrackedStories+" 条":GoalBox.Items[hero.Goal];
                GoalBox.SelectedIndex=hero.Goal;
                ShowTransit.IsChecked=!hero.Compact;
                OptionsButton.Content=plan.UnknownLap?"指定周目":"规划选项";
                FillChoices();
            }
            else if(page==2)
            {
                OtherTitle.Text=Current?.Steam==null?"手动确认":
                    ConfirmedCount()==Current.Steam.Unlocked.Count?"Steam 已解锁":"已解锁 · 含手动确认";
                OtherCount.Text=ConfirmedCount()+" / 43";
            }
            else
            {
                OtherTitle.Text="誓约材料";
                OtherCount.Text="7 种";
            }
            if(page==2 && Position.Scope==3 && missingTrophy==null) Position.Scope=0;
            var filters=page==2 && Current?.Steam!=null?
                new[]{"全部成就","未解锁","已解锁","缺失道具"}:scopes[page];
            ScopeBox.ItemsSource=page==2 && missingTrophy==null?filters.Take(3):filters;
            ScopeBox.SelectedIndex=Position.Scope;
            DeskSearch.Text=Position.Query;
            var groups=(InQuests?QuestSections():SectionList()).ToList();
            Sections.ItemsSource=groups;
            Sections.SelectedItem=groups.FirstOrDefault(x=>x.Key==Position.Section)??groups[0];
            Position.Section=((Section)Sections.SelectedItem).Key;
            FitDesk(ActualWidth>0 && ActualWidth<1010,ActualHeight>0 && ActualHeight<685);
            filling=false;
            RenderRows();
        }
        void FillChoices()
        {
            ManualJourney.Visibility=VisibleIf(Current?.Journey==0);
            LapBox.SelectedIndex=hero.ManualLap;
            FinalBox.SelectedIndex=Array.IndexOf(finalValues,hero.Ending);
            PathBox.SelectedIndex=Array.IndexOf(branchValues,hero.Priority);
            TrackingHint.Visibility=VisibleIf(plan.EmptyTracking);
            OptionsHeader.Visibility=FinalOptions.Visibility=ShowTransit.Visibility=VisibleIf(!plan.EmptyTracking);
            OptionsHeading.Text=plan.FullCollection?"收集范围":"支线安排";
            ExtraBox.Visibility=ExtraHint.Visibility=VisibleIf(!plan.FullCollection && !plan.EmptyTracking);
            ExtraBox.SelectedIndex=plan.IncludeExtras?1:0;
            ExtraHint.Text=plan.IncludeExtras?"顺路补齐缺少的奖励，不额外增加周目。":"只安排完成目标所需的支线，保留手动追踪。";
            ShadeOptions.Visibility=VisibleIf(plan.ShowShadeOption);
            TryShade.IsChecked=plan.ShadeSelected;
            Say(ShadeHint,plan.ShowShadeOption?plan.ShadeNote:"");
            Say(ShadeRecovery,plan.ShowShadeOption?"":plan.ShadeRecovery);
            DlcBox.SelectedIndex=hero.Dlc;
            VersionOptions.Visibility=VisibleIf(plan.FullCollection || plan.IncludeExtras);
            ExtraRangeLabel.Visibility=VisibleIf(!plan.FullCollection);
            System.Windows.Automation.AutomationProperties.SetName(DlcBox,plan.FullCollection?OptionsHeading.Text:ExtraRangeLabel.Text);
            Branch.Visibility=VisibleIf(!plan.EmptyTracking && (plan.Conflict || hero.Priority!=""));
            BranchNote.Text=plan.Conflict?plan.BranchNote:"当前没有需要取舍的两条支线。";
            string planned=EndingTitle(plan.First);
            string choice=Itinerary.Finals.Contains(hero.Ending)?itinerary.Roads[hero.Ending].Title:"";
            FinalNote.Text=hero.Ending=="over"?"只安排收尾与后续周目。":
                choice!="" && hero.Goal==0 && plan.Confirmed(itinerary.Trophies.Single(t=>t.Id==hero.Ending))?
                    "所选结局已确认。"+(planned==""?"":"本轮安排   ·   "+planned):
                choice!="" && planned!=choice?"所选结局的前置未满足，已顺延。"+(planned==""?"":"本轮建议"+planned+"。"):
                planned!=""?"本轮安排   ·   "+planned:"仅按收集目标安排路线。";
            JourneyClue.Text=Current==null?"检测存档后，进度按角色保存在本机。":
                !plan.CanRead?"本轮事件无法确认。可手动核对前置与已完成步骤。":
                "已识别 "+Current.Facts.Fires.Count+" 处营火、"+Current.Facts.Dead.Count+" 位本轮首领。"+
                (Current.Facts.Uncertain.Count==0?"":"另有 "+Current.Facts.Uncertain.Count+" 位需核对。");
        }
        void ChangeGoal(object s,SelectionChangedEventArgs e)
        {
            if(filling || GoalBox.SelectedIndex<0) return;
            trail.Clear();
            hero.Goal=GoalBox.SelectedIndex;
            positions[1]=new Bookmark();
            ResetCalendar();
            SavePlan();
        }
        void ChangeArea(object s,SelectionChangedEventArgs e)
        {
            if(filling || AreaBox.SelectedIndex<0 || page!=1) return;
            Position.Area=AreaBox.SelectedIndex==0?"":AreaBox.SelectedItem.ToString();
            Position.Selection="";
            Choices.Visibility=Visibility.Collapsed;
            RenderRows();
        }
        void ChangeShade(object s,RoutedEventArgs e)
        {
            if(filling || page!=1 || !plan.ShowShadeOption) return;
            hero.TryShade=TryShade.IsChecked==true;
            ResetCalendar();
            SavePlan();
        }
        void ChangeTransit(object s,RoutedEventArgs e)
        {
            if(filling || page!=1) return;
            hero.Compact=ShowTransit.IsChecked!=true;
            SavePlan();
        }
        void ChangeChoices(object s,SelectionChangedEventArgs e)
        {
            if(filling || page!=1 || !(s is ComboBox box) || box.SelectedIndex<0) return;
            int index=box.SelectedIndex;
            if(s==LapBox)
            {
                hero.ManualLap=index;
                positions[1]=new Bookmark();
            }
            else if(s==FinalBox) hero.Ending=finalValues[index];
            else if(s==PathBox) hero.Priority=branchValues[index];
            else if(s==ExtraBox && !plan.FullCollection && !plan.EmptyTracking) hero.Extras=index==1;
            else if(s==DlcBox) hero.Dlc=index;
            ResetCalendar();
            SavePlan();
        }
        void RenewRound(object s,RoutedEventArgs e)
        {
            if(book.Pending) { ResolveSlot(s,e);return; }
            if(!book.Guest && MessageBox.Show(this,"清除本轮的步骤、延后与分支选择？\n保留收集、追踪、成就、质变及强化记录。",
               "清空本轮标记",MessageBoxButton.YesNo,MessageBoxImage.Question,MessageBoxResult.No)!=MessageBoxResult.Yes) return;
            hero.ResetJourney();
            if(Current?.HistoryReadable==true) hero.Defeated=Current.Facts.Dead.ToList();
            positions[1]=new Bookmark();
            trail.Clear();SavePlan();
        }
        void ResetJourney(object s,RoutedEventArgs e)
        {
            if(book.Pending) { ResolveSlot(s,e);return; }
            if(!book.Guest && MessageBox.Show(this,"清除当前角色的规划、追踪和过往收集记录，按本次检测重建？\n保留成就确认、其他角色、存档与备份。",
                "重置角色规划",MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)!=MessageBoxResult.Yes) return;
            book.ResetCharacter();
            Replan(true);ShowReceipt();
        }
        void ShowChoices(object s,RoutedEventArgs e)
        {
            if(Choices.Visibility==Visibility.Visible && s!=ConflictButton) { HideChoices(s,e);return; }
            ReadingPane.Visibility=Rest.Visibility=Visibility.Collapsed;
            Choices.Visibility=Visibility.Visible;
            DeskScroll.ScrollToTop();
            if(s==ConflictButton) PathBox.BringIntoView();
        }
        void HideChoices(object s,RoutedEventArgs e)
        {
            Choices.Visibility=Visibility.Collapsed;
            DescribeSelection();
        }
        void ReviewJourney(object s,RoutedEventArgs e)
        {
            trail.Clear();
            positions[1]=new Bookmark{Scope=6,Section=plan.First.ToString()};
            Choices.Visibility=Visibility.Collapsed;
            UpdateDesk();
        }
        void ChooseSection(object s,SelectionChangedEventArgs e)
        {
            if(filling || !(Sections.SelectedItem is Section group)) return;
            trail.Clear();
            if(InQuests)
            {
                Position.Query="";
                filling=true;DeskSearch.Clear();filling=false;
            }
            Position.Section=group.Key;
            Position.Selection="";
            Choices.Visibility=Visibility.Collapsed;
            if((page==1 && Position.Scope>=3) || (page==2 && Position.Scope==3))
            {
                Position.Scope=0;Position.Query="";
                if(page==2) missingTrophy=null;
                UpdateDesk();return;
            }
            RenderRows();
        }
        void ChangeScope(object s,SelectionChangedEventArgs e)
        {
            if(filling || ScopeBox.SelectedIndex<0) return;
            trail.Clear();
            int previous=Position.Scope;
            Position.Scope=ScopeBox.SelectedIndex;
            Position.Selection="";
            Choices.Visibility=Visibility.Collapsed;
            if(page==1 && Position.Scope>=3)
            {
                Position.Section=plan.First.ToString();
                Position.Query=Position.Area="";
            }
            if(page==2 && previous==3)
            {
                Position.Selection=missingTrophy?.Id??"";
                missingTrophy=null;
                Position.Query="";
            }
            UpdateDesk();
        }
        void FindSteps(object s,TextChangedEventArgs e)
        {
            DeskHint.Visibility=VisibleIf(DeskSearch.Text=="");
            if(filling || page==0) return;
            Position.Query=DeskSearch.Text;
            Position.Selection="";
            deskDebounce.Stop();deskDebounce.Start();
        }
        IEnumerable<Step> RouteScope()
        {
            int scope=Position.Scope;
            switch(scope)
            {
                case 4: return plan.History.Where(x=>x.Done).OrderByDescending(x=>x.Manual).ThenBy(x=>x.Order);
                case 5: return plan.History.Where(x=>x.Deferred);
                case 6: return plan.Checkpoints();
            }
            var steps=plan.Steps.Where(x=>Position.Section=="*" || x.Lap==LapSelected);
            switch(scope)
            {
                case 1: return steps.Where(x=>x.DisplayLimit.Kind==LimitKind.Hard || x.DisplayLimit.Kind==LimitKind.Branch || x.Group=="结局" || x.Key=="bowCheck");
                case 2: return steps.Where(x=>x.Review||x.Reason!="");
                case 3: return steps.Where(x=>x.Review || x.DisplayLimit.Kind!=LimitKind.None || x.Group=="首领" || x.Group=="结局" ||
                    x.Item!=null && (itinerary.Drops[x.Item.Id].Soul!=0 || x.Item.Cycle>1 || x.Item.Achievement) ||
                    new[]{"blackOrb","leonEnd","eyesPickup","eyes","oath","yuriaEnd","bowCheck","coat","hawk","morion","scholar","shiraEnd","painter"}.Contains(x.Key));
                default: return steps.Where(s=>DisplayRouteStep(s) || Position.RevealTransit && s.Identifier==Position.Selection);
            }
        }
        DeskLine RouteLine(Step step)
        {
            string tag=HasReminders(step)?"支线提醒":step.Optional&&step.Tag==""?"顺路":step.Tag;
            return new DeskLine{
                Key=step.Identifier,Title=step.Title,Item=step.Item,Step=step,Search=step.Search+RouteKind(step),
                Subtitle=(Position.Section=="*"||InQuests?RoundTitle(step.Lap)+"   ·   ":"")+step.Location+"   ·   "+RouteKind(step),
                Tag=tag,Tone=PriorityColor(tag),
                Icon=step.Item==null?symbols[step.Group]:null
            };
        }
        IEnumerable<DeskLine> TrophyScope()
        {
            if(Position.Scope==3 && missingTrophy!=null)
            {
                foreach(int id in missingTrophy.Items.Where(id=>!plan.Has(id)))
                {
                    var row=byId[id];
                    yield return new DeskLine{Key=Step.For(id),Title=row.Item.Name,Item=row.Item,
                        Subtitle=row.Item.Journey+"   ·   "+row.Item.Fire,Tag=Current==null?"":row.StatusText,Tone=row.Tone,Search=row.Item.Terms};
                }
                yield break;
            }
            foreach(var t in itinerary.Trophies)
            {
                if(Position.Section!="" && t.Group!=Position.Section) continue;
                bool confirmed=plan.Confirmed(t);
                if(Position.Scope==1&&confirmed || Position.Scope==2&&!confirmed) continue;
                string evidence=plan.Evidence(t);
                string tag=plan.Automatic(t)?"已解锁":confirmed?"手动确认":Current?.Steam!=null?"未解锁":"待确认";
                yield return new DeskLine{Key=t.Id,Title=t.Title,Subtitle=evidence==""?t.Group:t.Group+"   ·   "+evidence,
                    Tag=tag,Tone=PriorityColor(tag),Trophy=t,
                    Icon=tag=="已解锁"?CheckSign:tag=="手动确认"?PenSign:tag=="未解锁"?LockSign:QuestionSign,
                    Search=Item.Normalize(t.Title+t.Group+t.Detail+String.Join("",t.Items.Select(i=>byId[i].Item.Name)))};
            }
        }
        void FitStockRows()
        {
            bool stacked=StrategyRows.ActualWidth<540;
            StrategyRows.Tag=stacked?"stacked":null;
            RewardHeaders.Visibility=VisibleIf(page==3 && !stacked);
        }
        void RowsResized(object sender,SizeChangedEventArgs e)
        {
            if(page==3 && e.WidthChanged) FitStockRows();
        }
        IEnumerable<DeskLine> PactScope()
        {
            foreach(var row in stock)
            {
                bool dlc=row.Offer.Key=="spear";
                if(Position.Section!="" && (Position.Section=="dlc")!=dlc) continue;
                if(Position.Scope==1&&dlc || Position.Scope==2 && (Current==null || row.Missing.Length==0)) continue;
                string qty=Current==null?"未检测":row.Bag.HasValue?"共 "+(row.Bag+row.Box):"待核对";
                string name=byId[row.Offer.Pact].Item.Name;
                yield return new DeskLine{Key=row.Offer.Key,Title=row.Caption,Stock=row,Item=row.Item,
                    Subtitle=name+(Current!=null&&row.Bag.HasValue?"   ·   背包 "+row.Bag+"   仓库 "+row.Box:""),
                    Tag=qty,Tone=PriorityColor(qty),Search=row.Item.Terms+Item.Normalize(name+row.First.Item.Name+string.Concat(row.Second.Select(r=>r.Item.Name)))};
            }
        }
        void RenderRows()
        {
            deskDebounce.Stop();
            if(page==0) return;
            var data=InQuests?QuestRows():page==1?RouteScope().Select(RouteLine):page==2?TrophyScope():PactScope();
            if(page==1 && Position.Area!="") data=data.Where(r=>r.Step.InArea(Position.Area));
            string Term(string input)=>Item.Normalize(input).Replace("黑色印记","黑暗印记").Replace("敌对白色影子","白色影子");
            string query=Term(Position.Query);
            if(query!="")
            {
                var terms=Position.Query.Split((char[])null,StringSplitOptions.RemoveEmptyEntries)
                    .Select(Term).ToArray();
                data=data.Where(r=>terms.All(r.Search.Contains)).OrderByDescending(r=>Item.Normalize(r.Title)==query)
                    .ThenByDescending(r=>Item.Normalize(r.Title).Contains(query));
            }
            var rows=data.ToList();
            string title=InQuests?(query!=""?"搜索结果":((Section)Sections.SelectedItem)?.Title??"支线任务"):page==1?(Position.Scope==3?"换周目前核对":Position.Scope==4?"已完成":Position.Scope==5?"本轮已延后":
                Position.Scope==6?"本轮进度":Position.Section=="*"?"全部周目":RoundTitle(LapSelected)):
                page==2?(Position.Scope==3?missingTrophy.Title:"成就清单"):"誓约库存";
            DeskTitle.Text=title+"   /   "+rows.Count+(InQuests?" 条":" 项");
            DeskTitle.ToolTip=DeskTitle.Text;
            if(page==2)
            {
                Batch.Visibility=VisibleIf(Position.Scope!=3);
                Batch.Content=Position.Scope==2?"撤销当前确认":"批量确认";
                Batch.IsEnabled=Current!=null && rows.Any(row=>row.Trophy!=null && !plan.Automatic(row.Trophy) &&
                    (Position.Scope==2?plan.Confirmed(row.Trophy):row.Trophy.Id!="all" && !plan.Confirmed(row.Trophy)));
            }
            filling=true;
            StrategyRows.ItemTemplate=(DataTemplate)StrategyRows.Resources[page==3?"PactLine":"TaskLine"];
            StrategyRows.ItemsSource=rows;
            var pick=rows.FirstOrDefault(r=>r.Key==Position.Selection)??rows.FirstOrDefault();
            StrategyRows.SelectedItem=pick;
            Position.Selection=pick?.Key??"";
            if(pick!=null) StrategyRows.ScrollIntoView(pick);
            filling=false;
            EmptyDesk.Visibility=VisibleIf(rows.Count==0);
            EmptyDesk.Text=InQuests && Position.Section!="*"?"当前筛选无结果，可切换到「全部支线」":
                query!=""||Position.Area!=""?"没有匹配项":InQuests?"暂无支线":
                page==1 && plan.EmptyTracking && Position.Scope==0?"暂无追踪目标":
                page==1 && Position.Scope==3?"未列出待核对的关键目标":
                page==1 && Position.Scope==0?"本轮没有待办":page==3&&Current==null?"请先检测存档":"此分组暂无记录";
            if(Choices.Visibility!=Visibility.Visible) DescribeSelection();
        }
        void PickStep(object s,SelectionChangedEventArgs e)
        {
            if(filling || page==0) return;
            Position.Selection=Picked?.Key??"";
            Choices.Visibility=Visibility.Collapsed;
            DescribeSelection();
        }
    }
}
