using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        readonly JournalStore book;
        readonly Itinerary itinerary;
        readonly CancellationTokenSource delivery=new CancellationTokenSource();
        readonly DispatcherTimer deskDebounce=new DispatcherTimer{Interval=TimeSpan.FromMilliseconds(120)};
        readonly string[] pageLabels={"收集图鉴","周目规划","成就进度","誓约管理","支线任务"};
        // Match the navigation IDs, which differ from the tabs' visual order.
        static readonly (string rail,string list,string detail,string hover,string selected,string accent)[] pageColors={
            ("#1A1F24","#14191E","#20262C","#262F38","#313D46","#C8D5E3"), // 收集图鉴
            ("#142239","#0F1B2E","#192A42","#203150","#263C55","#A3C9F3"), // 周目规划
            ("#22211F","#1B1A19","#2A2825","#32302C","#3E3931","#E6C99D"), // 成就进度
            ("#1B2326","#141B1D","#222C2F","#293539","#2D3E42","#9DD0CB"), // 誓约管理
            ("#1F2026","#18191E","#25262D","#2D2E36","#373946","#C6C1E5")  // 支线任务
        };
        Button[] tabsByPage;
        void ApplyPageColors()
        {
            var colors=pageColors[page];
            for(int i=0;i<tabsByPage.Length;i++) tabsByPage[i].Tag=i==page?"active":null;
            Resources["PageRail"]=tabsByPage[page].Background;
            Resources["PageAccent"]=tabsByPage[page].Foreground;
            Resources["PageList"]=Ink.Brush(colors.list);
            Resources["PageDetail"]=Ink.Brush(colors.detail);
            Resources["PageHover"]=Ink.Brush(colors.hover);
            Resources["PageSelected"]=Ink.Brush(colors.selected);
        }
        readonly string[] finalValues={"","usurp","end","link","over"};
        readonly string[] branchValues={"","sirris","heysel"};
        readonly string[][] scopes={
            new string[0],
            new[]{"全部步骤","截止提醒","待核对","收尾检查","已完成","已延后","核对进度"},
            new[]{"全部成就","待确认","已确认","缺失道具"},
            new[]{"全部材料","可刷取","缺少奖励"},new[]{"全部支线"}
        };
        sealed class Bookmark
        {
            public string Section="", Area="", Query="", Selection="";
            public int Scope;
            public string Milestone="";
            public bool ListMode,RevealTransit;
        }
        readonly Bookmark[] positions={null,new Bookmark(),new Bookmark(),new Bookmark(),new Bookmark()};
        readonly Stack<Bookmark> trail=new Stack<Bookmark>();
        Bookmark Position=>positions[page];
        int page;
        DateTime detectedAt;
        Planner plan;
        HeroPlan hero=>book.Plan;
        List<Stock> stock;
        bool filling=true,sending;
        Trophy missingTrophy;
        DeskLine Picked=>StrategyRows.SelectedItem as DeskLine;
        static Visibility VisibleIf(bool show)=>show?Visibility.Visible:Visibility.Collapsed;
        static void Say(TextBlock block,string text)
        {
            block.Text=text;
            block.Visibility=VisibleIf(!string.IsNullOrEmpty(text));
        }

        void InitDesk()
        {
            // Tab labels, icons and surfaces keep their own colors even when inactive.
            tabsByPage=new[]{IndexTab,RouteTab,TrophyTab,PactTab,QuestTab};
            for(int i=0;i<tabsByPage.Length;i++)
            {
                tabsByPage[i].Background=Ink.Brush(pageColors[i].rail);
                tabsByPage[i].Foreground=Ink.Brush(pageColors[i].accent);
            }
            ApplyPageColors();
            Mark0.Data=symbols["全部图鉴"];Mark2.Data=symbols["成就所需"];Mark3.Data=symbols["誓约"];
            QuestMark.Data=Geometry.Parse("M5,1 L9,5 5,9 1,5 Z M5,9 V16 Q5,20 10,20 H15 M19,16 L23,20 19,24 15,20 Z M6,12 H13 Q19,12 19,6 V3 M15,7 L19,3 23,7");
            Mark1.Data=Geometry.Parse("M1,5 L8,2 16,6 23,3 V19 L16,22 8,18 1,21 Z M8,2 V18 M16,6 V22");
            SwordMark.Data=symbols["武器"];
            DeskGlass.Data=Magnifier.Data;
            symbols["行进"]=Ink.Icon("位置");
            symbols["结局"]=Ink.Icon("篝火");
            symbols["首领"]=symbols["防具"];
            symbols["强化"]=symbols["武器"];
            symbols["支线"]=Mark1.Data;
            FinalBox.ItemsSource=new[]{"自动安排","优先 · 火的篡位者","优先 · 传火终结","优先 · 初始之火的继承者","本轮已结束"};
            PathBox.ItemsSource=new[]{"自动安排","优先希里丝","优先海泽尔"};
            ExtraBox.ItemsSource=new[]{"只做必要支线","顺路多拿支线奖励"};
            DlcBox.ItemsSource=new[]{"仅本体","本体 + 绘画世界","本体 + 环印城","本体 + 双 DLC"};
            LapBox.ItemsSource=new[]{"未指定 · 按一周目预览","一周目","二周目","三周目","四周目","五周目","六周目","七周目","八周目以上"};
            deskDebounce.Tick+=(s,e)=>{deskDebounce.Stop();RenderRows();};
            filling=false;
        }

        void FitDesk(bool tight,bool low)
        {
            if(Desk==null) return;
            DeskRail.Width=new GridLength(tight?164:202);
            DeskSide.Width=new GridLength(CalendarVisible?CalendarPaneWidth:InQuests?(tight?Math.Max(257,ActualWidth*.36):Math.Min(490,ActualWidth*.36)):tight?Math.Max(228,ActualWidth*.305):Math.Min(416,ActualWidth*.308));
            if(page==3 && Picked?.Stock!=null) ShowSupplyCounts(Picked.Stock);
            DeskPane.Margin=CalendarVisible?new Thickness(18,2,18,16):tight?new Thickness(13,12,13,18):new Thickness(22,18,22,24);
            DeskFilter.Margin=tight?new Thickness(9,10,9,0):new Thickness(16,15,16,0);
            ScopeBox.Width=tight?103:126;
            AreaBox.Width=tight?98:148;
            foreach(Button tab in TopNav.Children) tab.FontSize=tight?14:15;
            OtherCount.FontSize=low?25:31;
            Summary.FontSize=tight?15:17;
            DeskHint.Text=tight?"搜索":InQuests?"搜索人物、支线或奖励":page==1?"搜索目标、篝火或前置":page==2?"搜索成就、道具":"搜索誓约、材料或奖励";
        }

        void DeskMessage()
        {
            if(InQuests) { SetMessage(Current==null?"支线预览":RoundTitle(plan.First)+"   ·   "+plan.Stories.Count(q=>q.Complete)+" / 34 条已完成");return; }
            if(page==2) { SetMessage(Current.Steam==null?"Steam 本地记录不可用，可手动确认":"");return; }
            if(page==3) { SetMessage("✓ 已持有    ○ 未持有    ? 待核对    ·    库存仅含背包和仓库");return; }
            if(plan.EmptyTracking) { SetMessage(plan.ShadeRecovery);return; }
            string note=plan.UnknownLap?"周目未知，请在规划选项指定。":!plan.CanRead?"本轮事件待核对。":"";
            if(note!="") note+="   ";
            SetMessage(note+"收过 "+plan.Seen+"/"+entries.Count+"   ·   目标还缺 "+plan.Remaining+" 件"+
                (hero.Goal==0?"   ·   成就 "+ConfirmedCount()+"/43":""));
        }
        void DeskKeys(KeyEventArgs e)
        {
            if(FullStory.IsVisible) { StoryKeys(e);return; }
            if(CalendarVisible) { CalendarKeys(e);return; }
            if(e.Key==Key.F && Keyboard.Modifiers==ModifierKeys.Control)
            { DeskSearch.Focus();DeskSearch.SelectAll(); e.Handled=true; }
            else if(e.Key==Key.Escape && !(e.OriginalSource is ComboBox box && box.IsDropDownOpen))
            {
                if(Choices.IsVisible) HideChoices(null,null);
                else if(page==1 && trail.Count>0) PreviousStep(null,null);
                else if(DeskSearch.Text!="") DeskSearch.Clear();
                else if(InQuests) ShowCalendar(null,null);
                else if(page==2&&Position.Scope==3) ReturnToTrophy();
                else return;
                e.Handled=true;
            }
            else if(e.Key==Key.Enter && DeskSearch.IsKeyboardFocused)
            {
                RenderRows();StrategyRows.Focus();e.Handled=true;
            }
        }

        void ResolveSlot(object s,RoutedEventArgs e)
        {
            if(!book.Pending) return;
            var result=MessageBox.Show(this,"此槽位的角色或存档进度有变动。\n\n是    沿用原角色的收集记录\n否    为新角色重新规划，替换此槽位的旧规划\n取消    暂时预览，不保存更改\n\n同一存档的成就确认记录会保留。",
                "核对角色   ·   "+Current.Name,MessageBoxButton.YesNoCancel,MessageBoxImage.Question,MessageBoxResult.Cancel);
            if(result==MessageBoxResult.Cancel) return;
            book.Choose(result==MessageBoxResult.Yes);
            if(s!=null)
            {
                Replan(true);
                if(Detail.DataContext is Entry row) ItemControls(row);
                ShowReceipt();
            }
        }
        void Replan(bool reset=false)
        {
            if(reset)
            {
                for(int i=1;i<positions.Length;i++) positions[i]=new Bookmark();
                missingTrophy=null;
                FullStory.Visibility=Visibility.Collapsed;
                ResetCalendar();
                trail.Clear();beforeItem=null;
                ReturnLink.Visibility=Visibility.Collapsed;
                stock=EmberAtlas.Stock.For(Current,catalog).ToList();
                Choices.Visibility=Visibility.Collapsed;
            }
            var previous=plan;
            plan=new Planner(itinerary,book.Account,hero,Current,entries);
            if(!reset && previous!=null && previous.EmptyTracking!=plan.EmptyTracking)
            {
                positions[1]=new Bookmark();
                trail.Clear();
                if(!InQuests && beforeItem?.OriginPage!=4) ResetCalendar();
            }
            IndexQuestSteps();
            if(CalendarVisible && selectedBand!=null && linkedStep==null)
            {
                var story=plan.Stories.FirstOrDefault(s=>s.Story.Id==Position.Selection);
                if(story?.Next!=null) selectedBand=Bands(story).First(b=>b.Keys.Contains(story.Next.Id));
            }
            if(page!=0) UpdateDesk();
        }
        void SavePlan()
        {
            book.Save();
            Replan();
            ShowReceipt();
        }
        void SwitchPage(object s,RoutedEventArgs e)
        {
            if(s==QuestTab) { ShowCalendar(s,e);return; }
            Navigate(s==RouteTab?1:s==TrophyTab?2:s==PactTab?3:0);
        }
        void Navigate(int target)
        {
            deskDebounce.Stop();
            bool searchPending=debounce.IsEnabled;
            debounce.Stop();
            if(page==0 && target!=0 && searchPending) RefreshList();
            IndexView restore=null;
            if(page==0 && beforeItem!=null)
            {
                if(target==beforeItem.Page) restore=beforeItem;
                beforeItem=restore?.Parent;
                ReturnLink.Visibility=Visibility.Collapsed;
                if(restore!=null)
                {
                    ApplyIndex(restore);
                    Detail.ScrollToVerticalOffset(restore.DetailOffset);
                }
            }
            FullStory.Visibility=Visibility.Collapsed;
            if(page!=target)
            {
                page=target;
                ApplyPageColors();
            }
            FitHeader();
            Guide.Visibility=VisibleIf(CalendarVisible);
            if(InQuests && Current==null && Position.Section=="") Position.Section="*";
            IndexPage.Visibility=VisibleIf(page==0);
            Desk.Visibility=VisibleIf(page!=0);
            Choices.Visibility=Visibility.Collapsed;
            if(page!=0)
            {
                UpdateDesk();
                if(restore!=null) RestoreDesk(restore);
            }
            else if(Detail.DataContext is Entry row) ItemControls(row);
            ShowReceipt();
        }

        void ViewItem(object s,RoutedEventArgs e) { if(Picked?.Item!=null) OpenItem(Picked.Item); }
        void ItemControls(Entry row)
        {
            var i=row.Item;
            bool eligible=itinerary.Drops.ContainsKey(i.Id);
            Pin.Visibility=VisibleIf(eligible);
            Pin.Content=hero.Tracked.Contains(i.Id)?"取消追踪":"加入追踪";
            Pin.ToolTip="在周目规划中选择「指定追踪」查看";
            var offer=Offering.For(i.Id);
            ItemFarm.Tag=offer?.Key;
            ItemFarm.Visibility=VisibleIf(offer!=null && offer.Key!="spear");
            ItemFarm.ToolTip=Current==null?"检测存档后可带入当前角色库存":"带入当前角色的库存，核对后再确认";
            ItemFarm.IsEnabled=Current!=null && !sending;
            RecordItem.Visibility=VisibleIf(Current!=null && eligible && !hero.Seen.Contains(i.Id));
            RecordItem.Content=hero.Manual.Contains(i.Id)?"撤销收过":"标记收过";
            RecordItem.ToolTip="仅修改本地规划记录，当前持有以检测结果为准";
        }
        void PinItem(object s,RoutedEventArgs e)
        {
            var i=page==0?(Detail.DataContext as Entry)?.Item:Picked?.Item;
            if(i==null || !itinerary.Drops.ContainsKey(i.Id)) return;
            bool add=!hero.Tracked.Contains(i.Id);
            HeroPlan.Set(hero.Tracked,i.Id,add);
            SavePlan();
            if(page==0)
            {
                ItemControls(byId[i.Id]);
                if(!book.Pending&&!book.Failed) SetMessage((add?"已加入追踪   ·   周目规划 → 指定追踪":"已取消追踪")+(book.Guest?"   ·   本次预览有效":""));
            }
        }
        void RememberItem(object s,RoutedEventArgs e)
        {
            if(Current==null||!(Detail.DataContext is Entry row)||!itinerary.Drops.ContainsKey(row.Item.Id)||
                hero.Seen.Contains(row.Item.Id)) return;
            HeroPlan.Set(hero.Manual,row.Item.Id,!hero.Manual.Contains(row.Item.Id));
            SavePlan();ItemControls(row);
        }
        void OpenSword(object s,RoutedEventArgs e) { ActivateSword(""); }
        void SendItem(object s,RoutedEventArgs e)
        {
            if(Current!=null && s is Button b && b.Tag is string route && route!="") ActivateSword(route);
        }
        async void ActivateSword(string route)
        {
            if(sending) return;
            sending=true;
            SwordOpen.IsEnabled=Scan.IsEnabled=Slots.IsEnabled=ItemFarm.IsEnabled=ToSword.IsEnabled=false;
            SetMessage("正在打开誓约胜利之剑… 如有启动提示，请先处理。");
            try
            {
                byte[] message=SwordLink.Request(route==""?null:Current,detectedAt,route);
                int result=await Task.Run(()=>SwordLink.Deliver(message,delivery.Token));
                SetMessage(result==2?(route==""?"已打开誓约胜利之剑":"已带入 "+Current.Name+" 的库存预览，确认后才更新。"):
                    result==3?"刷取工具正在执行任务，请在空闲时重试。":
                    result==6?"已取消启动，库存未更改。":
                    result==7?"启动修复未完成，请查看启动检查结果。":
                    result==5?"刷取工具已有未保存的编辑，请处理后重试。":"刷取工具未接受预览，请核对版本。");
            }
            catch(OperationCanceledException) {}
            catch(Exception ex) { SetMessage("无法联动。"+ex.Message); }
            finally
            {
                sending=false;
                SwordOpen.IsEnabled=Scan.IsEnabled=Slots.IsEnabled=true;
                ItemFarm.IsEnabled=ToSword.IsEnabled=Current!=null;
            }
        }
    }
}
