using System;
using System.Linq;
using System.Collections.Generic;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;


namespace EmberAtlas
{
    public partial class AtlasWindow
    {
        TravelScale scale;
        double location,lead,tail,returnLocation,returnVertical;
        string scaleEdition;
        double RegionWidth=>narrowGuide?190:238;
        double CalendarPaneWidth=>Math.Min(455,Math.Max(338,ActualWidth*.37));
        // The detail pane overlays the map. Only edge text should move when it opens.
        double VisibleTrackWidth=>selectedBand==null?lead+tail:
            Math.Max(0,Math.Min(lead+tail,Guide.ActualWidth-RailSize-CalendarPaneWidth-3));
        readonly TranslateTransform frozenRail=new TranslateTransform();
        readonly TranslateTransform frozenAxis=new TranslateTransform();
        readonly TranslateTransform fireDrift=new TranslateTransform();
        Brush phaseGrid;
        readonly List<Action<double>> edgeUpdates=new List<Action<double>>();
        readonly Dictionary<QuestState,Action<Road>> highlightSpan=new Dictionary<QuestState,Action<Road>>();
        readonly List<(TextBlock text,double x,double half)> fireLabels=new List<(TextBlock,double,double)>();
        readonly List<(Button cell,double center)> ticks=new List<(Button,double)>();

        readonly Dictionary<Button,(CalendarBand band,string key,Brush normal)> stepCells=new Dictionary<Button,(CalendarBand,string,Brush)>();
        enum CalendarFocus { Inspect, Fire, AlternateFire, Deadline, Card }
        string FocusFire(Road node)=>calendarFocus==CalendarFocus.AlternateFire && node.AlternateFire!=""?
            node.AlternateFire:node.Fire;
        CalendarFocus calendarFocus;
        internal string BrowsedRegion=>QuestCalendar.Stages[edition][scale.Region(location)];
        Button focusedTick;
        // Brightness follows the pointer, ember colour follows confirmed fire data.
        static readonly Brush litFire=new LinearGradientBrush(Color.FromRgb(44,30,22),Color.FromRgb(84,40,18),90);
        static readonly Brush selectedFire=new LinearGradientBrush(Color.FromRgb(79,38,17),Color.FromRgb(151,61,15),90);
        Brush FireBackground(bool lit,bool selected)=>lit?(selected?selectedFire:litFire):
            (Brush)Resources[selected?"PageSelected":"PageRail"];
        void InitRuler()
        {
            // The bottom scrollbar is the fire strip's pixel axis, including during a drag.
            // WPF scrolls the actual rows. Keep the corner fixed during a pan.
            AxisScroll.ScrollChanged+=(o,e)=>{if(e.OriginalSource==AxisScroll) frozenAxis.X=e.HorizontalOffset;};
        }
        // Slide only the text within a wide region, never its hit target or borders.
        void PositionLabels(double offset)
        {
            double left=offset-lead,right=left+VisibleTrackWidth;
            for(int i=0;i<Columns && i+1<GuideAxis.Children.Count;i++)
            {
                var label=(StackPanel)((Button)GuideAxis.Children[i+1]).Content;
                double start=scale.Edges[i],end=scale.Edges[i+1];
                double a=Math.Max(start,left),b=Math.Min(end,right);
                label.Visibility=VisibleIf(b-a>=85);
                label.Width=Math.Max(0,b-a-4);
                ((TranslateTransform)label.RenderTransform).X=(a+b-start-end)/2;
            }
            foreach(var label in fireLabels)
                label.text.Opacity=label.x-label.half<left || label.x+label.half>right?0:1;
        }
        void RegisterFireLabel(TextBlock text,double x)
        {
            text.Measure(new Size(double.PositiveInfinity,double.PositiveInfinity));
            fireLabels.Add((text,x,text.DesiredSize.Width/2+2));
        }
        void PrepareScale()
        {
            if(scaleEdition!=edition) location=0;
            scaleEdition=edition;
            scale=new TravelScale(plan,edition,RegionWidth);
            double width=Math.Max(260,Guide.ActualWidth-RailSize-SystemParameters.VerticalScrollBarWidth);
            // Leave room for the selected fire to the left of the detail pane.
            lead=Math.Round(Math.Min(width*.35,Math.Max(86,Guide.ActualWidth-CalendarPaneWidth-RailSize-72)));
            tail=width-lead;
            ScaleNeedle.Margin=new Thickness(RailSize+lead,0,0,0);
            GuideAxis.Width=GuideRows.Width=RailSize+lead+scale.Edges.Last()+tail;
            fireDrift.X=RailSize+lead;
            GuideAxis.HorizontalAlignment=GuideRows.HorizontalAlignment=HorizontalAlignment.Left;
            NextGuide.Width=RailSize;
            RegionFilter.Content=stage<0?"仅本地区":"全部地区";
            stepCells.Clear();highlightSpan.Clear();edgeUpdates.Clear();ClearFocus();ticks.Clear();focusedTick=null;
            // One cached map for the whole calendar. Tint only individually lit
            // fires, never a guessed continuous prefix or a completed quest.
            var phases=new DrawingGroup();
            void Zone(double x,double spanWidth,string color)=>phases.Children.Add(new GeometryDrawing(
                Ink.Brush(color),null,new RectangleGeometry(new Rect(x,0,spanWidth,1))));
            Zone(0,GuideRows.Width,pageColors[page].list);
            fireLabels.Clear();
            StageStops.Children.Clear();
            StageStops.Margin=new Thickness(lead,0,tail+SystemParameters.VerticalScrollBarWidth,0);
            for(int i=0;i<Columns;i++)
            {
                var points=scale.Groups[i];
                int col=i;
                for(int j=0;j<points.Length;j++)
                {
                    var p=points[j];
                    bool lit=plan.Progress.Lit(p);
                    bool known=plan.Progress.Known(p)!=null;
                    double center=scale.Center(i,j);
                    var cell=Cell(p.Name,FireBackground(lit,false),"#473E34");
                    cell.Tag=lit;
                    var tick=scale.Ticks[i][j];
                    cell.Width=tick.Widths[0];
                    double x=fireDrift.X+tick.Left;
                    if(lit) Zone(x,tick.Width,"#281D17");
                    else if(j%2==1) Zone(x,tick.Width,pageColors[page].rail);
                    Zone(x,1,j==0?"#454853":lit?"#573520":"#303239");
                    cell.BorderThickness=new Thickness(j==0?2:1,0,0,0);
                    var caption=Caption((lit?"✓ ":known?"◇ ":"")+p.Name,lit?"#FFAA56":known?"#E7DBBB":"#CFC3B0",
                        p.Name.Length>=9?12:13,lit);
                    caption.HorizontalAlignment=HorizontalAlignment.Center;
                    RegisterFireLabel(caption,tick.Center(0));
                    cell.Content=caption;
                    cell.ToolTip=QuestCalendar.Stages[edition][col]+"   ·   "+p.Name+(lit?" 已点燃":known?" 进度已确认，点燃未知":" 未确认点燃");
                    cell.ToolTip+="\n左右拖动浏览 · 点击定位";
                    cell.Click+=(o,e)=>Seek(center);
                    ticks.Add((cell,center));
                    StageStops.Children.Add(cell);
                    for(int k=1;k<tick.Widths.Count;k++)
                    {
                        double target=scale.Units(tick.Center(k));
                        var extra=new Border{Width=tick.Widths[k],ToolTip=p.Name+" · 同阶段的后续步骤"};
                        extra.SetBinding(Border.BackgroundProperty,new System.Windows.Data.Binding("Background"){Source=cell});
                        var row=new Grid();
                        row.Children.Add(new Border{Height=1,Background=Ink.Brush(lit?"#986139":"#554B3E")});
                        var label=Caption(k==1?"同阶段":"◆",lit?"#F2B16E":"#AC9B82",k==1?12:9);
                        label.HorizontalAlignment=HorizontalAlignment.Center;
                        RegisterFireLabel(label,tick.Center(k));
                        var mark=new Border{Child=label,Padding=new Thickness(9,0,9,0),HorizontalAlignment=HorizontalAlignment.Center};
                        mark.SetBinding(Border.BackgroundProperty,new System.Windows.Data.Binding("Background"){Source=cell});
                        row.Children.Add(mark);
                        extra.Child=row;
                        extra.MouseLeftButtonUp+=(o,e)=>Seek(target);
                        StageStops.Children.Add(extra);
                        Zone(x+tick.Widths.Take(k).Sum(),1,lit?"#39261A":"#2B2D34");
                    }
                }
            }
            phaseGrid=new DrawingBrush(phases){Stretch=Stretch.Fill};
            phaseGrid.Freeze();
        }
        void Seek(double units)
        {
            if(scale==null || ticks.Count==0) return;
            var last=scale.Ticks.Last().Last();
            location=Math.Max(ticks.First().center,Math.Min(scale.Units(last.Center(last.Widths.Count-1)),units));
            GuideScroll.ScrollToHorizontalOffset(scale.Pixels(location));
            PaintScale(location);
        }
        void PaintScale(double value)
        {
            FireScroll.ScrollToHorizontalOffset(scale.Pixels(value));
            AxisScroll.ScrollToHorizontalOffset(scale.Pixels(value));
            PositionLabels(scale.Pixels(value));
            int col=scale.Region(value);
            int index=scale.At(value).Index;
            var nearest=ticks.First(t=>t.center==scale.Center(col,index)).cell;
            if(nearest==focusedTick) return;
            if(focusedTick!=null)
            {
                focusedTick.Background=FireBackground((bool)focusedTick.Tag,false);
                if((bool)focusedTick.Tag) ((TextBlock)focusedTick.Content).Foreground=Ink.Brush("#FFAA56");
            }
            focusedTick=nearest;
            focusedTick.Background=FireBackground((bool)nearest.Tag,true);
            if((bool)nearest.Tag) ((TextBlock)nearest.Content).Foreground=Ink.Brush("#FFC477");
        }
        void SyncRegions(object sender,ScrollChangedEventArgs e)
        {
            if(e.OriginalSource!=GuideScroll || scale==null || ticks.Count==0) return;
            frozenRail.X=e.HorizontalOffset;
            foreach(var update in edgeUpdates) update(e.HorizontalOffset-lead);
            location=scale.Units(e.HorizontalOffset);
            PaintScale(location);
        }
        void Reveal(int column)
        {
            if(column<0 || scale==null) return;
            string latest=plan.Progress.Latest(edition);
            Seek(column==plan.Progress.Column(edition)?scale.Locate(latest,column):column+.5);
        }
        void ToggleRegion(object sender,RoutedEventArgs e)
        {
            stage=stage<0?scale.Region(location):-1;
            FilterCalendar(sender,e);
        }
        void MoveRegion(object sender,RoutedEventArgs e)
        {
            Reveal(Math.Max(0,Math.Min(Columns-1,scale.Region(location)+int.Parse((string)((Button)sender).Tag))));
        }
        void RollRegions(object sender,MouseWheelEventArgs e)
        {
            Seek(scale.Units(scale.Pixels(location)-e.Delta*1.2));
            e.Handled=true;
        }
        UIElement dragSource;
        double dragX,origin;
        void BeginScaleDrag(object sender,MouseButtonEventArgs e)
        {
            dragSource=null;
            if(sender==GuideRows && e.GetPosition(GuideScroll).X<RailSize) return;
            dragSource=(UIElement)sender;
            dragX=e.GetPosition(Guide).X;
            origin=scale.Pixels(location);
        }
        void DragScale(object sender,MouseEventArgs e)
        {
            if(dragSource!=sender || e.LeftButton!=MouseButtonState.Pressed) return;
            double dx=dragX-e.GetPosition(Guide).X;
            if(!dragSource.IsMouseCaptured && Math.Abs(dx)<SystemParameters.MinimumHorizontalDragDistance) return;
            if(!dragSource.IsMouseCaptured) dragSource.CaptureMouse();
            Seek(scale.Units(origin+dx));
            e.Handled=true;
        }
        void EndScaleDrag(object sender,MouseButtonEventArgs e)
        {
            if(dragSource==null) return;
            if(dragSource.IsMouseCaptured) { dragSource.ReleaseMouseCapture();e.Handled=true; }
            dragSource=null;
        }
        void OutsideDetail(object sender,MouseButtonEventArgs e)
        {
            if(selectedBand==null) return;
            // A blank calendar click returns to the original view. Leave controls
            // at the pointer in place for a direct switch or a ruler drag.
            var control=e.OriginalSource as DependencyObject;
            while(control is Visual && control!=Guide && !(control is Button) && !(control is ScrollViewer))
                control=VisualTreeHelper.GetParent(control);
            CloseCalendarDetail(control==GuideScroll || control==Guide?null:sender,null);
        }
        void ClearFocus()
        {
            foreach(var pair in stepCells) pair.Key.Background=pair.Value.normal;
            foreach(var update in highlightSpan.Values) update(null);
            foreach(var update in edgeUpdates) update(GuideScroll.HorizontalOffset-lead);
            ScaleTip.Fill=Ink.Brush("#FFC47A");
            ScaleNeedle.Background=Ink.Brush("#87FFB372");
        }
        void FocusLimit(QuestState story,Road node)
        {
            if(!CalendarVisible || scale==null || node==null) return;
            var limit=plan.Marker(story,node);
            bool cutoff=calendarFocus==CalendarFocus.Deadline && limit.Kind!=LimitKind.None;
            double target=cutoff?scale.Deadline(limit):scale.Locate(FocusFire(node),-1);
            if(target<0) return;
            foreach(var pair in stepCells)
                pair.Key.Background=pair.Value.band==selectedBand && pair.Value.key==node.Id?
                    (Brush)Resources["PageSelected"]:pair.Value.normal;
            if(highlightSpan.TryGetValue(story,out var update)) update(node);
            if(calendarFocus==CalendarFocus.Inspect) return;
            if(calendarFocus==CalendarFocus.Card)
            {
                var local=DisplayChain(story).Where(n=>scale.Place(n)>=0).ToArray();
                int i=Array.IndexOf(local,node);
                if(i>=0) Seek(scale.Units(scale.StoryCenters(local)[i]));
                return;
            }
            GuideProgress.Text=(cutoff?limit.Label:"任务地点   "+FocusFire(node))+
                (limit.Kind==LimitKind.None||node.Fire==limit.Fire&&!cutoff?"":"    /    "+(cutoff?"行动地点 "+node.Fire:(limit.Kind==LimitKind.Branch?"分支地点 ":"参考营火 ")+limit.Fire));
            GuideProgress.ToolTip=GuideProgress.Text;
            ScaleTip.Fill=ScaleNeedle.Background=Ink.Brush(cutoff?ToneFor(limit):PriorityColor(Priority(story,node)));
            Seek(target);
        }
    }
}
