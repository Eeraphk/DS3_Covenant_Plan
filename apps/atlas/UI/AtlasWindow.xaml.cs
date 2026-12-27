using System;
using System.Linq;
using System.Diagnostics;
using System.Collections.Generic;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Automation;
using System.Windows.Threading;

namespace EmberAtlas
{
    public partial class AtlasWindow : Window
    {
        readonly Catalog catalog=new Catalog();
        List<Character> players=new List<Character>();
        List<Entry> entries;
        List<Entry> supplies;
        Dictionary<int,Entry> byId;
        List<Entry> ActiveRows => category==Catalog.Extra ? supplies : entries;
        bool updating=true,gridView;
        int gridColumns=2;
        readonly Geometry gridSymbol;
        string category="全部图鉴";
        string lastBackup="";
        string source="";
        readonly DispatcherTimer debounce=new DispatcherTimer {Interval=TimeSpan.FromMilliseconds(110)};
        readonly Dictionary<string,Geometry> symbols = new Dictionary<string,Geometry>();
        readonly string[] categories=new[]{"全部图鉴","成就所需"}.Concat(Catalog.Kinds).ToArray();
        readonly State[] statuses={State.Unknown,State.Missing,State.Held,State.Former,State.Review};
        Character Current => Slots.SelectedIndex>=0 && Slots.SelectedIndex<players.Count ? players[Slots.SelectedIndex] : null;
        public AtlasWindow():this(new JournalStore(System.IO.Path.Combine(Preferences.Folder,"Plans")))
        {
            rememberWindow=true;
            StayOnTop.IsChecked=Topmost=Preferences.AlwaysOnTop();
        }
        readonly bool rememberWindow;
        void ToggleTopmost(object sender,RoutedEventArgs e)
        {
            Topmost=StayOnTop.IsChecked==true;
            if(!rememberWindow) return;
            try { Preferences.RememberTopmost(Topmost); }
            catch(Exception ex) when(ex is System.IO.IOException || ex is UnauthorizedAccessException || ex is ArgumentException)
            { SetMessage("本次设置已生效，未能保存置顶偏好。"); }
        }
        internal AtlasWindow(JournalStore journal)
        {
            book=journal;
            itinerary=new Itinerary(catalog);
            InitializeComponent();
            gridSymbol=ViewSymbol.Data;
            SourceInitialized+=(s,e)=>Program.Frame(this);
            var screen=SystemParameters.WorkArea;
            Width=Math.Min(Width,screen.Width); Height=Math.Min(Height,screen.Height);
            Badge.Data=Ink.Icon("备份"); Magnifier.Data=Ink.Icon("搜索");
            Satchel.Data=symbols[Catalog.Extra]=Geometry.Parse("M3,8 L6,3 18,3 21,8 21,21 3,21 Z M3,8 H21 M7,8 V3 M17,8 V3 M9,8 V13 H15 V8");
            foreach(var k in categories.Concat(new[]{"盾牌"})) symbols[k]=Ink.Icon(k);
            Zones.ItemsSource=new[]{"全部区域"}.Concat(catalog.ById.Values.Select(i=>i.Zone).Distinct().OrderBy(z=>z)).ToArray();
            Editions.ItemsSource=new[]{"全部版本","游戏本体","DLC 1 · 绘画世界","DLC 2 · 环印城"};
            Cycles.ItemsSource=new[]{"全部周目","一周目起","二周目起","三周目起"};
            debounce.Tick+=(s,e)=>{debounce.Stop();RefreshList();};
            Closed+=(s,e)=>{debounce.Stop(); deskDebounce.Stop(); delivery.Cancel();};
            InitRuler();
            InitDesk();
            BuildRows();
        }

        void Fit(object sender,SizeChangedEventArgs e)
        {
            if (Filters==null) return;
            FitStory();
            bool tight=ActualWidth<1010, low=ActualHeight<685;
            RailWidth.Width=new GridLength(tight?183:200);
            DetailsWidth.Width=new GridLength(tight?Math.Max(224,ActualWidth*.285):Math.Min(386,ActualWidth*.28));
            FitDesk(tight,low);
            Medallion.Width=Medallion.Height=tight?70:103;
            DetailPane.Margin=tight?new Thickness(13,15,13,18):new Thickness(23,23,23,26);
            Filters.Margin=tight?new Thickness(9,11,9,0):new Thickness(18,17,18,0);
            FitHeader();
            BrandTitle.FontSize=tight?31:36;
            Mark1.Visibility=VisibleIf(ActualWidth>=840);
            ProgressLine.Width=Math.Min(300,Math.Floor(ActualWidth*.31));
            Progress.Width=ProgressLine.Width*progressFraction;
            Resources["CategoryHeight"]=Math.Min(39.0,Math.Max(33.0,Math.Floor((ActualHeight-(low?346:461))/11)));
            Options.Rows=ActualWidth<856 && Groups.Visibility==Visibility.Visible ? 2 : 1;
            Options.Height=Options.Rows==2?82:35;
            CategoryTitle.Margin=new Thickness(13,low?10:18,10+SystemParameters.VerticalScrollBarWidth,low?8:13);
            Hint.Text=tight?"搜索道具或地点":"搜索道具、别名、套装或地点";
        }
        void FitHeader()
        {
            bool compact=CalendarVisible && ActualHeight<635;
            Hero.Height=new GridLength(compact?56:ActualHeight<685?116:Math.Max(150,Math.Min(218,Math.Min(ActualWidth*.125,ActualHeight*.21))));
            BrandGroup.Visibility=VisibleIf(!compact);
            HeaderTools.Width=compact?double.NaN:278;
            HeaderTools.Orientation=compact?Orientation.Horizontal:Orientation.Vertical;
            StayOnTop.Margin=compact?new Thickness(0,0,14,0):new Thickness(0,0,0,5);
            Slots.Width=compact?278:double.NaN;
            Slots.Margin=compact?new Thickness(0,0,14,0):new Thickness(0,0,0,6);
            Privacy.Margin=compact?new Thickness(0,0,14,0):new Thickness(0,0,1,12);
        }
        void SetMessage(string msg)
        {
            Message.Text=msg;
            Message.ToolTip=msg;
        }
        double progressFraction;
        void BuildRows()
        {
            updating=true;
            var current=Current;
            entries=catalog.Compare(current);
            supplies=catalog.Compare(current,true);
            byId=entries.Concat(supplies).ToDictionary(x=>x.Item.Id);
            if(current!=null) book.Bind(source,lastBackup,detectedAt,current,entries,players);
            if(book.Pending && IsLoaded) ResolveSlot(null,null);
            Replan(true);
            var groups=new[]{"全部物资","原素与营火","武器强化","变质素材","铁匠余烬","誓约材料","誓约奖励",
                "特殊灵魂","普通灵魂","魔法卷轴","咒术书","奇迹圣典","商店骨灰","人物骨灰","钥匙","流程道具",
                "结局道具","薪王柴薪","支线信物","恢复与增益","解毒与抗性","武器附魔","投掷道具","寻宝道具",
                "探索与杂物","联机道具","弓箭","大弓箭","弩箭"}.Union(supplies.Select(x=>x.Item.Group)).Where(name=>name=="全部物资"||supplies.Any(x=>x.Item.Group==name));
            SupplyGroups.ItemsSource=groups.Select(name=>{
                var rows=supplies.Where(x=>name=="全部物资" || x.Item.Group==name).ToList();
                return new { Name=name,Count=(current==null?"":rows.Count(x=>x.Status==State.Held)+"/")+rows.Count,Symbol=(Geometry)null };
            }).ToList();
            int held=entries.Count(x=>x.Status==State.Held);
            CountTitle.Text=current==null?"总数":"已持有 / 总数";
            ProgressLine.Visibility=current==null?Visibility.Collapsed:Visibility.Visible;
            progressFraction=(double)held/entries.Count;
            Progress.Width=ProgressLine.Width*progressFraction;
            Summary.Text=current==null ? "本体 + 双 DLC"
                : string.Format("已持有   {0} / {1}     ·     {2:P1}",held,entries.Count,(double)held/entries.Count);
            Categories.ItemsSource=categories.Select(k=>{
                var items=entries.Where(x=>k=="全部图鉴" || (k=="成就所需"?x.Item.Achievement:x.Item.Kind==k)).ToList();
                string count=(current==null?"":items.Count(x=>x.Status==State.Held)+"/")+items.Count;
                return new { Name=k, Count=count, Symbol=symbols[k] };
            }).ToList();
            States.Visibility=current==null?Visibility.Collapsed:Visibility.Visible;
            States.ItemsSource=new[]{"全部状态","未持有","已持有","曾获得","待核对"};
            updating=false;
            Defaults(current==null ? 0 : entries.Any(x=>x.Status==State.Missing || x.Status==State.Former) ? 1 :
                     entries.Any(x=>x.Status==State.Review)?4:0);
        }
        sealed class IndexView
        {
            public IndexView Parent;
            public int OriginPage=>Parent?.OriginPage??Page;
            public string Kind="全部图鉴",SupplyGroup,Query="";
            public int Page,Zone,Edition,Cycle,Status,Group;
            public Entry Selection;
            public double Offset,DetailOffset;
            public string DeskKey,Link;
            public string[] Expanded;
            public double DeskOffset,LinkY;
            public double? PactRowY;
        }
        IndexView beforeItem;
        IndexView CurrentIndex(string link) => new IndexView
        {
            Page=page,Kind=category,SupplyGroup=(string)SupplyGroups.SelectedValue,Query=Search.Text,
            Zone=Zones.SelectedIndex,Edition=Editions.SelectedIndex,Cycle=Cycles.SelectedIndex,
            Status=States.SelectedIndex,Group=Groups.SelectedIndex,Selection=Items.SelectedItem as Entry,
            Offset=CategoryScroll.VerticalOffset,DetailOffset=Detail.VerticalOffset,
            DeskKey=Picked?.Key,DeskOffset=DeskScroll.VerticalOffset,
            PactRowY=page==3?SelectedDeskRow()?.TranslatePoint(new Point(),StrategyRows).Y:null,
            Expanded=detailSections.Where(p=>p.Value.body.Visibility==Visibility.Visible).Select(p=>p.Key).ToArray(),
            Link=link,LinkY=link==null?0:deskLinks[link].TranslatePoint(new Point(),DeskScroll).Y
        };
        void Defaults(int status) => ApplyIndex(new IndexView{Status=status});
        void ApplyIndex(IndexView view)
        {
            updating=true;
            category=view.Kind;
            Categories.SelectedIndex=Array.IndexOf(categories,category);
            Search.Text=view.Query;
            Zones.SelectedIndex=view.Zone;
            Editions.SelectedIndex=view.Edition;
            Cycles.SelectedIndex=view.Cycle;
            States.SelectedIndex=view.Status;
            SetGroups();
            if(category==Catalog.Extra) SupplyGroups.SelectedValue=view.SupplyGroup;
            else Groups.SelectedIndex=view.Group;
            updating=false;
            RefreshList(view.Selection);
            CategoryScroll.ScrollToVerticalOffset(view.Offset);
        }
        void Reset(object s,RoutedEventArgs e)
        {
            bool extra=category==Catalog.Extra;
            Defaults(0);
            if(extra) SupplyGroups.SelectedIndex=0;
        }
        void Widen(object s,RoutedEventArgs e)
        {
            string query=Search.Text;
            Defaults(0);
            Search.Text=query;
            RefreshList();
        }
        void ScrollCategories(object sender,MouseWheelEventArgs e)
        {
            CategoryScroll.ScrollToVerticalOffset(CategoryScroll.VerticalOffset-e.Delta*.85);
            e.Handled=true;
        }
        void ChangeSupplyGroup(object s,SelectionChangedEventArgs e)
        {
            if(updating || SupplyGroups.SelectedIndex<0) return;
            if(category!=Catalog.Extra)
            {
                updating=true;
                Categories.SelectedIndex=-1;
                category=Catalog.Extra;
                States.SelectedIndex=0;
                SetGroups();
                updating=false;
            }
            RefreshList();
        }
        void ChangeCategory(object s,SelectionChangedEventArgs e)
        {
            if (updating || Categories.SelectedIndex<0) return;
            category=categories[Categories.SelectedIndex];
            updating=true; SetGroups(); updating=false;
            RefreshList();
        }
        void SetGroups()
        {
            bool extra=category==Catalog.Extra;
            if(!extra) SupplyGroups.SelectedIndex=-1;
            bool show=category=="防具" || category=="武器" || category=="戒指";
            Groups.Visibility=show?Visibility.Visible:Visibility.Collapsed;
            Options.Rows=ActualWidth>0 && ActualWidth<856 && show?2:1;
            Options.Height=Options.Rows==2?82:35;
            if(extra) { Groups.ItemsSource=null; return; }
            Groups.ItemsSource=new[]{category=="防具"?"全部部位":"全部类型"}.Concat(ActiveRows
                .Where(x=>x.Item.Kind==category).Select(x=>x.Item.Group).Distinct()).ToArray();
            Groups.SelectedIndex=0;
        }
        void Changed(object sender,SelectionChangedEventArgs e) { if (!updating) RefreshList(); }
        void ClearQuery(object sender,RoutedEventArgs e)
        {
            var box=(TextBox)((Button)sender).Tag;
            box.Clear();
            box.Focus();
        }
        void SearchChanged(object sender,TextChangedEventArgs e)
        {
            Hint.Visibility=String.IsNullOrEmpty(Search.Text)?Visibility.Visible:Visibility.Hidden;
            if (updating) return;
            debounce.Stop(); debounce.Start();
        }
        void Keys(object s,KeyEventArgs e)
        {
            if(page!=0) { DeskKeys(e); return; }
            if(e.Key==Key.F && Keyboard.Modifiers==ModifierKeys.Control) { Search.Focus(); Search.SelectAll(); e.Handled=true; }
            if(e.Key==Key.Escape && Search.IsKeyboardFocused) { Search.Clear(); e.Handled=true; }
            if(e.Key==Key.Escape && !e.Handled && ReturnLink.IsVisible)
            { BackToSelection(null,null); e.Handled=true; }
            if(e.Key==Key.Enter && Search.IsKeyboardFocused)
            {
                RefreshList();
                if(Items.SelectedIndex>=0) { if(gridView) MoveFocusToTile(); else Items.Focus(); }
                e.Handled=true;
            }
            if(gridView && Tiles.IsKeyboardFocusWithin && Items.SelectedIndex>=0)
            {
                int index=Items.SelectedIndex;
                if(e.OriginalSource is Button b && b.DataContext is Entry focused) index=Items.Items.IndexOf(focused);
                switch(e.Key)
                {
                    case Key.Up: index-=gridColumns; break;
                    case Key.Down: index+=gridColumns; break;
                    case Key.Left: --index; break;
                    case Key.Right: ++index; break;
                    case Key.Home: index=0; break;
                    case Key.End: index=Items.Items.Count-1; break;
                    default: return;
                }
                Items.SelectedIndex=Math.Max(0,Math.Min(Items.Items.Count-1,index));
                MoveFocusToTile();
                e.Handled=true;
            }
        }
        void SwitchView(object sender,RoutedEventArgs e)
        {
            gridView=!gridView;
            Items.Visibility=gridView?Visibility.Collapsed:Visibility.Visible;
            Tiles.Visibility=gridView?Visibility.Visible:Visibility.Collapsed;
            ViewSymbol.Data=gridView?Geometry.Parse("M0,1 H3 M6,1 H17 M0,8 H3 M6,8 H17 M0,15 H3 M6,15 H17"):gridSymbol;
            ViewButton.ToolTip=gridView?"切换列表":"切换网格";
            AutomationProperties.SetName(ViewButton,(string)ViewButton.ToolTip);
            if(gridView) RebuildGrid(true);
            else
            {
                Tiles.ItemsSource=null;
                if(Items.SelectedItem!=null) Items.ScrollIntoView(Items.SelectedItem);
            }
        }

        void GridResized(object sender,SizeChangedEventArgs e)
        {
            // Below one full tile row, place the icon beside its name and status.
            if(e.HeightChanged) Tiles.Tag=e.NewSize.Height<150?"compact":null;
            if(gridView && e.WidthChanged) RebuildGrid(false);
        }
        // Virtualise complete, equal-height rows. Only visible tiles need decoded artwork.
        void RebuildGrid(bool refresh)
        {
            double usable=Math.Max(240,Tiles.ActualWidth-SystemParameters.VerticalScrollBarWidth-10);
            int columns=Math.Max(2,(int)(usable/122));
            Resources["TileWidth"]=Math.Floor(usable/columns)-4;
            if(!refresh && columns==gridColumns) return;
            gridColumns=columns;
            var rows=new List<Entry[]>();
            var data=(List<Entry>)Items.ItemsSource;
            for(int start=0;start<data.Count;start+=columns)
                rows.Add(data.GetRange(start,Math.Min(columns,data.Count-start)).ToArray());
            Tiles.ItemsSource=rows;
            ScrollToTile();
        }
        void ScrollToTile()
        {
            if(Items.SelectedIndex>=0 && Tiles.Items.Count>0)
                Tiles.ScrollIntoView(Tiles.Items[Items.SelectedIndex/gridColumns]);
        }
        void TileClick(object sender,RoutedEventArgs e)
        {
            var entry=(Entry)((Button)sender).DataContext;
            if(Items.SelectedItem==entry) FillDetails(entry);
            else Items.SelectedItem=entry;
        }
        void MoveFocusToTile()
        {
            ScrollToTile();
            Tiles.UpdateLayout();
            var row=Tiles.ItemContainerGenerator.ContainerFromIndex(Items.SelectedIndex/gridColumns);
            Button Find(DependencyObject node)
            {
                if(node is Button button && button.DataContext==Items.SelectedItem) return button;
                for(int n=0;n<VisualTreeHelper.GetChildrenCount(node);n++)
                {
                    var result=Find(VisualTreeHelper.GetChild(node,n));
                    if(result!=null) return result;
                }
                return null;
            }
            if(row!=null) Find(row)?.Focus();
        }
        FrameworkElement SelectedDeskRow()=>StrategyRows.ItemContainerGenerator.ContainerFromIndex(StrategyRows.SelectedIndex) as FrameworkElement;
        void OpenStockItem(object sender,RoutedEventArgs e)
        {
            var button=(Button)sender;
            // A link can be pressed before its parent supply has been selected.
            if(!(button.Tag is Item item) || !(ItemsControl.ContainerFromElement(StrategyRows,button) is ListBoxItem row)) return;
            row.IsSelected=true;
            OpenItem(item);
        }
        void OpenItem(Item item,string link=null,bool fromText=false)
        {
            var entry=byId[item.Id];
            if(debounce.IsEnabled) RefreshList();
            // Inspecting a material in the instructions should lead back to
            // the item being read, without losing its own return to the quest.
            if((beforeItem==null || fromText) && (page!=0 || Items.SelectedItem!=entry))
            {
                var origin=CurrentIndex(link);
                origin.Parent=beforeItem;
                beforeItem=origin;
            }
            if(page==0 && Items.Items.Contains(entry))
            {
                if(Items.SelectedItem==entry) FillDetails(entry);
                else Items.SelectedItem=entry;
                if(gridView) ScrollToTile(); else Items.ScrollIntoView(entry);
            }
            else
            {
                if(page!=0) Navigate(0);
                ApplyIndex(new IndexView{Kind=item.Kind,SupplyGroup=item.Group,Selection=entry});
            }
            // Wait for ScrollIntoView to realize the virtualized row, then give it context on both sides.
            var visit=beforeItem;
            Dispatcher.BeginInvoke(DispatcherPriority.Loaded,new Action(()=>{
                if(page!=0 || beforeItem!=visit || Items.SelectedItem!=entry) return;
                IndexPage.UpdateLayout();
                var rail=category==Catalog.Extra?SupplyGroups:Categories;
                var label=rail.ItemContainerGenerator.ContainerFromIndex(rail.SelectedIndex) as FrameworkElement;
                if(label!=null)
                {
                    double y=label.TranslatePoint(new Point(),CategoryScroll).Y;
                    if(y<0 || y+label.ActualHeight>CategoryScroll.ViewportHeight) CenterRow(CategoryScroll,label);
                }
                var view=gridView?Tiles:Items;
                var index=gridView?Items.SelectedIndex/gridColumns:Items.SelectedIndex;
                var row=view.ItemContainerGenerator.ContainerFromIndex(index) as FrameworkElement;
                if(RowViewport(row,view) is ScrollViewer scroll) CenterRow(scroll,row);
            }));
        }
        static ScrollViewer RowViewport(DependencyObject row,ListBox view)
        {
            for(var p=row;p!=null && p!=view;p=VisualTreeHelper.GetParent(p))
                if(p is ScrollViewer scroll) return scroll;
            return null;
        }
        static void CenterRow(ScrollViewer viewport,FrameworkElement row)
        {
            double middle=row.TranslatePoint(new Point(0,row.ActualHeight/2),viewport).Y;
            viewport.ScrollToVerticalOffset(viewport.VerticalOffset+middle-viewport.ViewportHeight/2);
        }
        void RefreshList(Entry focus=null)
        {
            debounce.Stop();
            int status=Math.Max(0,States.SelectedIndex);
            var filter=new Filter{Query=Search.Text,Kind=Categories.SelectedIndex>1?category:"",
                Achievement=category=="成就所需",
                Group=category==Catalog.Extra?(SupplyGroups.SelectedIndex>0?(string)SupplyGroups.SelectedValue:""):
                    Groups.SelectedIndex<=0?"":Groups.SelectedItem.ToString(),
                Zone=Zones.SelectedIndex<=0?"":Zones.SelectedItem.ToString(),
                Cycle=Cycles.SelectedIndex,Edition=Editions.SelectedIndex-1};
            bool global=category==categories[0] && Item.Normalize(Search.Text).Length>0;
            var scope=filter.Apply(global ? entries.Concat(supplies) : ActiveRows).ToList();
            bool Matches(Entry x,int i) => x.Status==statuses[i] || (i==1 && x.Status==State.Former);
            var filtered=status==0?scope:scope.Where(x=>Matches(x,status)).ToList();
            if (Current!=null)
            {
                var labels=new[]{"全部状态","未持有","已持有","曾获得","待核对"}.Select((s,i)=>
                    i==0?s:s+"   "+scope.Count(x=>Matches(x,i))).ToArray();
                if(!labels.SequenceEqual(States.Items.Cast<string>()))
                {
                    updating=true;
                    States.ItemsSource=labels;
                    States.SelectedIndex=status;
                    updating=false;
                }
            }
            CountLabel.Text=(global?"全局搜索":category==Catalog.Extra&&filter.Group!=""?filter.Group:category)+"   /   "+filtered.Count+" 项";
            NoMatches.Visibility=filtered.Count>0?Visibility.Collapsed:Visibility.Visible;
            if(filtered.Count==0)
                AllResults.Visibility=Item.Normalize(Search.Text).Length>0 &&
                     new Filter{Query=Search.Text}.Apply(entries.Concat(supplies)).Any() ?
                     Visibility.Visible:Visibility.Collapsed;
            if(focus!=null) Items.SelectedIndex=-1;
            Items.ItemsSource=filtered;
            Items.SelectedIndex=filtered.Count==0?-1:focus==null?0:Math.Max(0,filtered.IndexOf(focus));
            if(gridView) RebuildGrid(true);
            else if(filtered.Count>0) Items.ScrollIntoView(Items.SelectedItem);
            if(filtered.Count==0) { Detail.Visibility=Visibility.Hidden; Detail.DataContext=null; ReturnLink.Visibility=Visibility.Collapsed; }
        }
        void ShowEntry(object sender,SelectionChangedEventArgs e)
        {
            foreach(Entry old in e.RemovedItems) old.TileSelected=false;
            if(Items.SelectedItem is Entry entry) { entry.TileSelected=true; FillDetails(entry); }
        }
        void BackToSelection(object sender,RoutedEventArgs e)
        {
            if(beforeItem!=null) Navigate(beforeItem.Page);
        }
        void ViewMaterial(object sender,RoutedEventArgs e)
        {
            if(Stock.Tag is Entry material) OpenItem(material.Item);
        }
        void GuideText(TextBlock block,Item article,string text)
        {
            block.Inlines.Clear();
            int cursor=0;
            foreach(var mention in itinerary.GuideLinks(article,text))
            {
                if(mention.start>cursor) block.Inlines.Add(new Run(text.Substring(cursor,mention.start-cursor)));
                var item=mention.target;
                var link=new Hyperlink(new Run(item.Name)){Foreground=Ink.Brush("#FFBB82"),
                    ToolTip="查看"+item.DisplayName+"的获取方法",Cursor=Cursors.Hand};
                AutomationProperties.SetName(link,item.DisplayName);
                link.Click+=(s,e)=>{ e.Handled=true;OpenItem(item,fromText:true); };
                block.Inlines.Add(link);
                cursor=mention.start+item.Name.Length;
            }
            if(cursor<text.Length) block.Inlines.Add(new Run(text.Substring(cursor)));
        }
        void FillDetails(Entry entry)
        {
            Detail.Visibility=Visibility.Visible; Detail.DataContext=entry; Detail.ScrollToTop();
            ReturnLink.Visibility=VisibleIf(beforeItem!=null);
            if(beforeItem!=null)
            {
                ReturnLink.Content="←  "+(beforeItem.Page==0?"返回  "+beforeItem.Selection?.Item.DisplayName:pageLabels[beforeItem.Page]);
                ReturnLink.ToolTip=beforeItem.Page==0?beforeItem.Selection?.Item.DisplayName:pageLabels[beforeItem.Page];
            }
            var item=entry.Item;
            GuideText(ItemGuide,item,item.Guide);
            GuideText(ItemCaution,item,item.Caution);
            ItemControls(entry);
            Tags.Text=item.TypeLabel+(item.Dlc==0?"":"  ·  DLC "+item.Dlc)+"\n"+item.Journey+(item.Achievement?"  ·  ◆":"");
            string proof=entry.Evidence;
            if(item.Id==0x60000010 && entry.Status==State.Missing && plan!=null)
            {
                if(plan.Has(item.Id)) proof="已有收集记录，核对动作栏即可。";
                else if(plan.Passed("heysel")) proof="本轮已确认召唤，核对动作栏。";
                else if(plan.Conflicting("watchers")) proof="进度记录不一致，先核对监视者和动作栏。";
                else if(plan.Passed("watchers")) proof=plan.Source("watchers")+"，已过召唤时机。先核对动作栏。";
            }
            Evidence.Text=entry.StatusText+(proof.Length==0?"":"   ·   "+proof);
            Evidence.Visibility=entry.Status==State.Unknown?Visibility.Collapsed:Visibility.Visible;
            Bonfire.Text="篝火   "+item.Fire;
            Bonfire.Visibility=item.Fire==item.Zone?Visibility.Collapsed:Visibility.Visible;
            Warning.Visibility=item.Caution.Length==0 || (item.Kind=="戒指" && item.Caution.StartsWith("从第 ") && item.Caution.EndsWith("普通版与其他等级不能替代。"))?Visibility.Collapsed:Visibility.Visible;
            ShowOffering(entry);
            Related.Children.Clear();
            var family=new List<Entry>();
            if(item.Set!="")
            {
                family=entries.Where(x=>x.Item.Set==item.Set).ToList();
                if (item.Set=="黑手") family.AddRange(entries.Where(x=>x.Item.Set=="刺客"&&
                    (x.Item.Group=="手部"||x.Item.Group=="腿部")));
                SetTitle.Text=item.Set+"套装"+(Current==null?"":"   "+family.Count(x=>x.Status==State.Held)+"/"+family.Count);
            }
            else if(item.Kind=="戒指")
            {
                family=entries.Where(x=>x.Item.Kind=="戒指" && x.Item.Name.Split('+')[0]==item.Name.Split('+')[0]).ToList();
                SetTitle.Text="同名戒指";
            }
            else if(item.Guide.Contains("冶炼炉"))
            {
                family=entries.Where(x=>x.Item.Guide==item.Guide).ToList();
                SetTitle.Text="同一灵魂可炼成";
            }
            SetTitle.Visibility=family.Count<2?Visibility.Collapsed:Visibility.Visible;
            if (family.Count>1) foreach(var related in family) Link(Related,entry,related);
        }

        void Link(Panel parent,Entry current,Entry related,string prefix="")
        {
            string text=prefix+related.Item.DisplayName+(Current==null?"":"  ·  "+related.StatusText);
            var pair=new DockPanel();
            pair.Children.Add(new ContentPresenter{Content=related.Item,ContentTemplate=(DataTemplate)FindResource("Thumb"),
                Width=31,Height=31,Margin=new Thickness(0,0,8,0)});
            pair.Children.Add(new TextBlock{Text=text,TextWrapping=TextWrapping.Wrap,VerticalAlignment=VerticalAlignment.Center});
            var button=new Button {Style=(Style)FindResource("Flat"), HorizontalAlignment=HorizontalAlignment.Stretch,
                HorizontalContentAlignment=HorizontalAlignment.Stretch,Padding=new Thickness(1,3,1,3),
                Foreground=Ink.Brush(related==current?"#FFAF79":related.Tone), ToolTip=related.Item.Guide,
                Content=pair};
            AutomationProperties.SetName(button,text);
            if(parent==Pointers) BindDeskItem(button,related.Item,"pointer/"+related.Item.Id);
            else button.Click+=(s,args)=>OpenItem(related.Item);
            parent.Children.Add(button);
        }

        void ShowOffering(Entry entry)
        {
            Stock.Visibility=Offers.Visibility=Visibility.Collapsed;
            Stock.Tag=null;
            Gifts.Children.Clear();
            var offer=Offering.For(entry.Item.Id);
            if (offer==null) return;
            var material=byId[offer.Material];
            if (entry!=material)
            {
                Stock.Visibility=Visibility.Visible;
                Stock.Tag=material;
                StockIcon.Content=material.Item;
                string status=material.Status==State.Held?material.Evidence:
                    material.Status==State.Unknown?"查看获取方法":material.Status==State.Missing?"当前未持有":material.StatusText;
                StockText.Text=material.Item.Name+"\n"+status;
                AutomationProperties.SetName(Stock,StockText.Text);
            }
            Offers.Visibility=Visibility.Visible;
            OfferTitle.Text="累计献上   ·   "+byId[offer.Pact].Item.Name;
            if(entry.Item.Id!=offer.Pact) Link(Gifts,entry,byId[offer.Pact],"徽记   ");
            Link(Gifts,entry,byId[offer.First],"10   ");
            foreach(int id in offer.Last) Link(Gifts,entry,byId[id],"30   ");
        }

        void SwitchCharacter(object s,SelectionChangedEventArgs e)
        {
            if(!updating && Current!=null) { BuildRows(); ShowReceipt(); }
        }
        void ShowReceipt()
        {
            Decide.Visibility=VisibleIf(book.Pending);
            if(book.Pending) { SetMessage("存档回退或角色有变动，核对后再保存规划。");return; }
            if(book.Failed) { SetMessage("本地规划记录无法读写。更改只在本次有效，原记录已保留。"); return; }
            if(Current==null) { SetMessage("");return; }
            if(page!=0) { DeskMessage();return; }
            SetMessage(!Current.HistoryReadable?"历史记录未通过校验，仅显示现有物品":
                entries.Any(x=>x.Status==State.Review) || supplies.Any(x=>x.Status==State.Review)?"部分条目待核对":"");
        }
        internal void Present(List<Character> roster, string selectedSource,string verifiedPath, DateTime saved,bool reused,long elapsed)
        {
            var previous=source==selectedSource && Current!=null ? Current.Index : -1;
            updating=true;
            players=roster; source=selectedSource;
            Slots.ItemsSource=players.Select(c=>c.Label).ToArray();
            Slots.SelectedIndex=Math.Max(0,players.FindIndex(c=>c.Index==previous));
            Slots.Visibility=Visibility.Visible; Privacy.Visibility=Visibility.Collapsed;
            lastBackup=verifiedPath; detectedAt=saved;
            OpenFolder.Visibility=Visibility.Visible;
            ScanText.Text="重新检测";
            BuildRows();
            OpenFolder.ToolTip=string.Format("存档 {0:yyyy/MM/dd HH:mm} · {1}备份已校验 · {2} ms",
                saved,reused?"复用":"新建",elapsed);
            ShowReceipt();
        }
        private void Choose(object s,RoutedEventArgs e)
        {
            var picker=new ScanWindow(source) { Owner=this };
            if(picker.ShowDialog()==true)
            {
                var result=picker.Result;
                var steam=SteamProgress.Read(result.Players[0].AccountId);
                foreach(var player in result.Players) player.Steam=steam;
                Present(result.Players,picker.SourcePath,result.VerifiedPath,result.SavedAt,result.Reused,result.Elapsed);
                if (!picker.Remembered) SetMessage("备份已校验，检测完成。目录偏好保存失败，下次请重新选择。");
            }
        }
        private void OpenBackup(object s,RoutedEventArgs e)
        {
            try
            {
                string path=Backup.ValidateLocal(lastBackup);
                if(!File.Exists(path)) throw new IOException("未找到上次检测的备份。");
                Process.Start(new ProcessStartInfo{ FileName=System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows),"explorer.exe"),
                    Arguments="/select,\""+path+"\"",UseShellExecute=false });
            }
            catch(Exception ex) { SetMessage("打开备份目录失败。"+ex.Message); }
        }
        private void Help(object s,RoutedEventArgs e)
        {
            MessageBox.Show(this,"适用于原版 PC 存档。建议退出游戏后检测。如需在游戏中查看，勾选「游戏中单次复制」，避开存档图标出现时。只反映已落盘的数据。\n\n"+
              "Windows 复制两份，两份一致并校验备份后才解析。图鉴只读取副本内容，不写回。相同备份复用，不自动删除。非官方工具无法承诺零封禁风险。\n\n"+
              "按角色统计装备、背包、仓库和动作。未持有包含曾获得。物资附录不计入收藏率。\n\n"+
              "周目规划按角色记录。成就读取匹配账号的 Steam 本地缓存，可能存在同步延迟。手动确认只保存在本机。\n\n"+
              "从「前往刷取」只带入当前角色的库存预览，在誓约胜利之剑里核对数量和目标后再确认。\n\n"+
              "Ctrl+F 搜索，Esc 清空搜索或返回。资料归属见 NOTICE.txt。",
              "全收集图鉴   ·   检测说明",MessageBoxButton.OK,MessageBoxImage.Information);
        }
    }
}
