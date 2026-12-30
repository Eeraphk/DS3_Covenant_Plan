using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Windows.Forms;
using State = StartupHealth.State;
using Report = StartupHealth.Snapshot;

// One surface owns the user's source acknowledgement and current report.
// File eligibility stays in StartupHealth, process startup stays in Start.
internal static class CheckWindow {
    static CheckWindow() { Application.EnableVisualStyles(); }
    static bool Contrast { get { return SystemInformation.HighContrast; } }
    static Color Paper { get { return Contrast ? SystemColors.Window : Color.White; } }
    static Color Ink { get { return Contrast ? SystemColors.WindowText : Color.FromArgb(30, 42, 56); } }
    static Color Muted { get { return Contrast ? SystemColors.WindowText : Color.FromArgb(80, 96, 115); } }
    static Color Rule { get { return Contrast ? SystemColors.WindowText : Color.FromArgb(224, 230, 235); } }

    static Color Accent(State state) {
        if (Contrast) return SystemColors.WindowText;
        if (state == State.Good) return Color.FromArgb(10, 112, 77);
        if (state == State.Error) return Color.FromArgb(180, 42, 50);
        return Color.FromArgb(151, 82, 0);
    }

    static Color Tint(State state) {
        if (Contrast) return SystemColors.Window;
        if (state == State.Good) return Color.FromArgb(232, 247, 240);
        if (state == State.Error) return Color.FromArgb(255, 237, 237);
        return Color.FromArgb(255, 245, 222);
    }

    static string Status(State state) {
        switch (state) {
        case State.Error: return "异常";
        case State.Restricted: return "受限";
        case State.Missing: return "缺失";
        case State.Warning: return "需注意";
        default: return "正常";
        }
    }

    static State Summary(Report report, bool atlas, out string heading, out string action) {
        if (atlas) {
            var issue = report.Rows.FirstOrDefault(row => row.Status == State.Error);
            if (report.Invalid) {
                heading = "图鉴启动检查未通过";
                action = issue == null ? "请查看异常项或复制诊断。" : issue.Note + "。";
            } else if (report.CanRepair) {
                heading = "图鉴缺少启动文件";
                action = "请双击「启动检查（无法启动时使用）.exe」核对来源并补齐缺件。";
            } else {
                heading = report.Severity == State.Good ? "图鉴启动组件正常" : "图鉴组件已通过，部分信息需核对";
                action = "请双击「启动全收集图鉴.exe」打开图鉴。";
            }
            return report.Severity;
        }
        if (report.Invalid) {
            heading = "启动检查未通过";
            action = "请先处理标为“异常”的项目。如需帮助，请复制诊断。";
            return State.Error;
        }
        if (report.CanRepair) {
            heading = "检测到下载限制";
            action = "确认来源可信后，双击「启动誓约胜利之剑.exe」按提示修复。";
            return State.Restricted;
        }
        if (report.CaptureWarning) {
            heading = "部分采集组件异常";
            action = "主窗口可用于查看进度。录制或刷取前，请先核对下方列出的组件。";
            return State.Warning;
        }
        if (report.Rows.Any(row => row.Status == State.Warning)) {
            heading = "启动组件已通过，部分信息需核对";
            action = "请查看标为“需注意”的项目。检查程序不会修改任何文件。";
            return State.Warning;
        }
        heading = "启动组件正常";
        action = "请双击「启动誓约胜利之剑.exe」打开主窗口。";
        return State.Good;
    }

    static void DrawStatus(Graphics g, State state, Rectangle bounds) {
        g.SmoothingMode = SmoothingMode.AntiAlias;
        int d = Math.Min(bounds.Height, bounds.Width) - 4;
        g.TranslateTransform((bounds.Width - d) / 2f, (bounds.Height - d) / 2f);
        g.ScaleTransform(d / 32f, d / 32f);
        using (var fill = new SolidBrush(Accent(state)))
        using (var pen = new Pen(Paper, 2.8f) { StartCap=LineCap.Round, EndCap=LineCap.Round, LineJoin=LineJoin.Round }) {
            g.FillEllipse(fill, 0, 0, 32, 32);
            if (state == State.Good)
                g.DrawLines(pen, new[] { new Point(9,16), new Point(14,21), new Point(23,11) });
            else if (state == State.Error) {
                g.DrawLine(pen, 11, 11, 21, 21);
                g.DrawLine(pen, 21, 11, 11, 21);
            } else {
                g.DrawLine(pen, 16, 9, 16, 17);
                g.DrawLine(pen, 16, 23, 16, 23.1f);
            }
        }
    }

    sealed class ToolTab : Button {
        bool selected;
        public ToolTab() {
            FlatStyle = FlatStyle.Flat;
            FlatAppearance.BorderSize = 0;
            Cursor = Cursors.Hand;
            DoubleBuffered = true;
        }

        internal void Display(string tool, Report snapshot, bool active, Font normal, Font bold) {
            selected = active;
            Text = tool + " · " + snapshot.Verdict;
            AccessibleDescription = active ? "当前检查明细" : "查看这款工具的检查明细";
            ForeColor = Accent(snapshot.Severity);
            BackColor = active ? Paper : Contrast ? SystemColors.Control : Color.FromArgb(243,246,249);
            Font = active ? bold : normal;
            Invalidate();
        }

        protected override void OnPaint(PaintEventArgs e) {
            base.OnPaint(e);
            int h = selected ? Math.Max(3, Height / 15) : 1;
            using (var brush = new SolidBrush(selected ? ForeColor : Rule))
                e.Graphics.FillRectangle(brush, 0, Height - h, Width, h);
        }
    }

    sealed class Results : DataGridView {
        internal Results(Report report, Font strong, Func<int,int> px) {
            DoubleBuffered = true;
            AccessibleName = "启动检查明细";
            Dock = DockStyle.Fill;
            BackgroundColor = Paper;
            BorderStyle = BorderStyle.None;
            ReadOnly = true;
            AllowUserToAddRows = AllowUserToDeleteRows = AllowUserToResizeRows = false;
            RowHeadersVisible = false;
            EnableHeadersVisualStyles = false;
            GridColor = Rule;
            CellBorderStyle = DataGridViewCellBorderStyle.SingleHorizontal;
            ColumnHeadersBorderStyle = DataGridViewHeaderBorderStyle.None;
            ColumnHeadersHeightSizeMode = DataGridViewColumnHeadersHeightSizeMode.DisableResizing;
            ColumnHeadersHeight = px(34);
            ColumnHeadersDefaultCellStyle = new DataGridViewCellStyle {
                BackColor = Contrast ? SystemColors.Control : Color.FromArgb(243,246,249),
                ForeColor = Muted, Font = strong, Padding = new Padding(px(10),0,px(6),0),
                Alignment = DataGridViewContentAlignment.MiddleLeft
            };
            DefaultCellStyle = new DataGridViewCellStyle {
                BackColor = Paper, ForeColor = Ink, Padding = new Padding(px(10),px(4),px(6),px(4)),
                WrapMode = DataGridViewTriState.True, Alignment = DataGridViewContentAlignment.MiddleLeft,
                SelectionBackColor = Contrast ? SystemColors.Highlight : Color.FromArgb(228,239,251),
                SelectionForeColor = Contrast ? SystemColors.HighlightText : Ink
            };
            RowTemplate.MinimumHeight = px(34);
            SelectionMode = DataGridViewSelectionMode.FullRowSelect;
            AutoSizeColumnsMode = DataGridViewAutoSizeColumnsMode.Fill;
            Columns.Add("item", "检查项目");
            Columns.Add("status", "状态");
            Columns.Add("note", "说明");
            foreach (DataGridViewColumn column in Columns) {
                column.SortMode = DataGridViewColumnSortMode.NotSortable;
                column.Resizable = DataGridViewTriState.False;
            }
            Columns[0].FillWeight = 56;
            // Keep the complete WebView2.WinForms.dll name visible even at
            // the minimum window width, including padding and the scrollbar.
            Columns[0].MinimumWidth = px(272);
            Columns[1].AutoSizeMode = DataGridViewAutoSizeColumnMode.None;
            Columns[1].Width = px(68);
            Columns[1].HeaderCell.Style.Alignment = DataGridViewContentAlignment.MiddleCenter;
            Columns[1].HeaderCell.Style.Padding = Padding.Empty;
            Columns[1].DefaultCellStyle.Alignment = DataGridViewContentAlignment.MiddleCenter;
            Columns[1].DefaultCellStyle.Padding = Padding.Empty;
            Columns[1].DefaultCellStyle.Font = strong;
            Columns[2].FillWeight = 44;
            Columns[2].DefaultCellStyle.ForeColor = Muted;
            foreach (var item in report.Rows.OrderBy(row => row.Status)) {
                var row = Rows[Rows.Add(item.Name, Status(item.Status), item.Note)];
                row.Cells[1].Style.ForeColor = Accent(item.Status);
                if (!Contrast) row.Cells[1].Style.SelectionForeColor = Accent(item.Status);
                if (item.Status != State.Good) row.DefaultCellStyle.BackColor = Tint(item.Status);
                foreach (DataGridViewCell cell in row.Cells) cell.ToolTipText = item.Diagnostic ?? item.Note;
            }
            AutoSizeRowsMode = DataGridViewAutoSizeRowsMode.AllCellsExceptHeaders;
            ClearSelection();
        }
    }

    static RichTextBox Original(Report report, Control parent) {
        var box = new RichTextBox {
            AccessibleName = "诊断原文", Dock = DockStyle.Fill, BackColor = Paper, ForeColor = Ink,
            BorderStyle = BorderStyle.None, ReadOnly = true, DetectUrls = false, HideSelection = false
        };
        // The native rich-edit control resets its formatting when it inherits
        // the parent font. Apply the colors only once it is in the form.
        parent.Controls.Add(box);
        box.Text = report.Text;
        string text = box.Text;
        foreach (var row in report.Rows) {
            if (row.Diagnostic == null) continue;
            int index = text.IndexOf(row.Diagnostic, StringComparison.Ordinal);
            if (index < 0) continue;
            int length = row.Diagnostic.Length;
            if (row.Status == State.Good && row.Diagnostic.EndsWith(" OK")) {
                index += length - 2;
                length = 2;
            }
            box.Select(index, length);
            box.SelectionColor = Accent(row.Status);
        }
        box.Select(0, 0);
        box.ScrollToCaret();
        return box;
    }

    static Icon WindowIcon() {
        // An inaccessible icon must not hide a diagnostic about the path itself.
        try { return Icon.ExtractAssociatedIcon(Application.ExecutablePath); }
        catch (Exception) { return null; }
    }

    enum Mode { ReadOnly, Inspect, Start, Legacy, Failure }

    internal static bool ConfirmLegacy(Report report) {
        using (var page = new Page(report, Mode.Legacy)) return page.ShowDialog() == DialogResult.OK;
    }

    internal static int Show(Report report, bool interactive, bool old, string[] launchArgs = null, Report atlas = null, int request = 0, int code = 0) {
        Mode mode = launchArgs != null ? Mode.Start : interactive ? Mode.Inspect : Mode.ReadOnly;
        using (var gate = interactive ? Start.TryOpenReport(request, code) : null) {
            if (interactive && gate == null) return 14;
            using (var page = new Page(report, mode, old, null, launchArgs, atlas, request, code)) {
                page.ShowDialog();
                return page.Result;
            }
        }
    }

    internal static void Failure(Report report, string recorded) {
        report.Text += Environment.NewLine + (recorded == null ? "无法保存日志，请复制本次诊断。" : "本机诊断记录在 " + recorded);
        using (var page = new Page(report, Mode.Failure, false, recorded)) {
            page.ShowDialog();
        }
    }

    sealed class Page : Form {
        readonly Font body = new Font("Microsoft YaHei UI", 9.5F);
        readonly Font strong = new Font("Microsoft YaHei UI", 9.5F, FontStyle.Bold);
        readonly Font large = new Font("Microsoft YaHei UI", 14F, FontStyle.Bold);
        readonly Icon icon = WindowIcon();
        readonly Mode mode;
        string[] launchArgs;
        bool Direct { get { return mode == Mode.Start; } }
        bool Legacy { get { return mode == Mode.Legacy; } }
        bool Interactive { get { return Direct || mode == Mode.Inspect; } }
        bool ShowSource { get { return Interactive && current.CanRepair; } }
        bool HasAction { get { return Legacy || ShowSource; } }
        readonly CheckBox source = new CheckBox();
        readonly ProgressBar progress = new ProgressBar { Style = ProgressBarStyle.Marquee, MarqueeAnimationSpeed = 26 };
        Start.LaunchStatus opening;
        bool working;
        int? result;
        readonly ToolTab swordTab = new ToolTab(), atlasTab = new ToolTab();
        Report sword, atlas;
        bool viewingAtlas;
        bool Shared { get { return atlas != null; } }
        bool AllHealthy { get { return sword.Healthy && (!Shared || atlas.Healthy); } }
        internal int Result { get { return result ?? (Direct ? 12 : AllHealthy ? 0 : 1); } }
        readonly Panel banner = new Panel(), badge = new Panel(), area = new Panel();
        readonly Label title = new Label(), hint = new Label(), scope = new Label();
        readonly Label section = new Label(), stats = new Label(), note = new Label();
        readonly Button toggle = new Button(), copy = new Button(), close = new Button(), action = new Button();
        readonly Timer monitor = new Timer { Interval = 950 };
        readonly Button refresh = new Button();
        readonly bool refreshable;
        bool checking;
        readonly float scale;
        Report current;
        State status;
        Results grid;
        RichTextBox raw;

        internal Page(Report report, Mode pageMode, bool old = false, string recorded = null,
                      string[] args = null, Report other = null, int request = 0, int code = 0) {
            mode = pageMode;
            sword = report;
            atlas = other;
            viewingAtlas = Shared && (request >= 3 || (request == 0 && atlas.Severity < sword.Severity));
            if (request >= 3) NoteAtlasFailure(request, code);
            launchArgs = args ?? new string[0];
            refreshable = !old && (mode == Mode.Inspect || mode == Mode.ReadOnly || Direct);
            SuspendLayout();
            Text = Shared ? Start.SharedTitle + (Interactive ? "" : "（只读）") :
                    "誓约胜利之剑 · " + (Legacy ? "旧版启动修复" : Direct ? "启动修复" :
                                        mode == Mode.Failure ? "启动失败" :
                                        Interactive ? "启动检查" : "启动检查（只读）");
            Font = body;
            BackColor = Paper;
            ForeColor = Ink;
            if (icon != null) Icon = icon;
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.None;
            using (var graphics = CreateGraphics()) scale = graphics.DpiX / 96f;
            var work = Screen.FromControl(this).WorkingArea;
            MinimumSize = new Size(Px(600), Px(438));
            ClientSize = new Size(Math.Min(Px(710), work.Width - Px(30)),
                                  Math.Min(Px(Shared ? 622 : 576), work.Height - Px(58)));
            if (Shared) {
                swordTab.TabIndex = 7;
                atlasTab.TabIndex = 8;
                swordTab.Click += delegate { ChooseTool(false); };
                atlasTab.Click += delegate { ChooseTool(true); };
                Controls.AddRange(new Control[] { swordTab, atlasTab });
                copy.AccessibleDescription = "复制两款工具的诊断信息";
            }

            badge.Paint += (sender,e) => DrawStatus(e.Graphics, status, badge.ClientRectangle);
            title.Font = large;
            section.Font = strong;
            foreach (var label in new[] {title,hint,scope,section,note}) label.TextAlign = ContentAlignment.MiddleLeft;
            scope.Visible = Legacy;
            banner.Controls.AddRange(new Control[] { badge, title, hint, scope });
            stats.ForeColor = note.ForeColor = Muted;
            stats.TextAlign = ContentAlignment.MiddleRight;
            area.Padding = new Padding(1);
            area.BackColor = Rule;
            foreach (var link in new[] { toggle, refresh }) {
                link.FlatStyle = FlatStyle.Flat;
                link.FlatAppearance.BorderSize = 0;
                link.ForeColor = Contrast ? SystemColors.HotTrack : Color.FromArgb(29,91,156);
                link.Cursor = Cursors.Hand;
            }
            refresh.Visible = refreshable;
            refresh.Text = "重新检查";
            refresh.Click += delegate { Recheck(); };
            toggle.Click += delegate { ShowRaw(grid.Visible); };
            copy.UseVisualStyleBackColor = true;
            copy.Click += delegate {
                try { Clipboard.SetText(sword.CombinedText(atlas)); copy.Text = "已复制"; }
                catch (ExternalException) {
                    ShowRaw(true);
                    raw.Focus();
                    raw.SelectAll();
                    copy.Text = "请按 Ctrl+C";
                }
            };
            close.Text = Direct || Legacy ? "取消" : "关闭";
            close.UseVisualStyleBackColor = true;
            close.DialogResult = DialogResult.Cancel;
            close.Click += delegate { if (working) RequestCancel(); };
            source.Text = "我确认此包来自 Eeraphk / DS3_Covenant_Plan 官方发布页";
            source.Cursor = Cursors.Hand;
            source.TabIndex = 0;
            action.TabIndex = 1;
            close.TabIndex = 2;
            refresh.TabIndex = 3;
            toggle.TabIndex = 4;
            copy.TabIndex = 5;
            area.TabIndex = 6;
            source.CheckedChanged += delegate { UpdateAction(); };
            action.Text = Legacy ? "确认来源并修复" : "修复并启动";
            if (Legacy) action.DialogResult = DialogResult.OK;
            if (Interactive) action.Click += delegate { RepairSelected(); };
            if (!Contrast) {
                action.FlatStyle = FlatStyle.Flat;
                action.FlatAppearance.BorderSize = 0;
                action.ForeColor = Color.White;
                action.BackColor = Accent(State.Restricted);
            }
            foreach (var b in new[] { toggle, copy, action, close }) b.Cursor = Cursors.Hand;
            progress.Visible = false;
            Controls.AddRange(new Control[] { banner, section, stats, refresh, area, source, note, toggle, copy, action, close, progress });
            monitor.Tick += delegate {
                if (!checking && !working && StartupHealth.RestrictionChanged(current)) Recheck();
            };
            CancelButton = close;
            AcceptButton = close;
            Present(viewingAtlas ? atlas : sword);
            if (mode == Mode.Failure) note.Text = recorded == null ? "无法保存日志，请复制诊断" : "已记录日志，路径见原文";
            Resize += delegate { if (WindowState != FormWindowState.Minimized) Arrange(); };
            Shown += delegate { grid.ClearSelection(); close.Focus(); };
            ResumeLayout(true);
        }

        int Px(int value) { return (int)Math.Round(value * scale); }

        void UpdateAction() {
            action.Enabled = !checking && !working && (Legacy || (ShowSource && source.Checked));
            if (ShowSource && !checking && !working)
                note.Text = source.Checked ? "已确认来源" : "请先核对来源";
            if (!Contrast) {
                action.BackColor = action.Enabled ? Accent(State.Restricted) : Color.FromArgb(232,235,239);
            }
        }

        string atlasFailure;

        void NoteAtlasFailure(int request, int code) {
            atlasFailure = request == 3 ? "Windows 错误 " + code :
                request == 4 ? "图鉴退出码 " + code : "图鉴启动错误 0x" + code.ToString("X8");
            if (atlas.Healthy) atlas.AddFailure("图鉴未能启动，请查看原文和系统提示", atlasFailure);
            else atlas.Text += Environment.NewLine + atlasFailure + Environment.NewLine;
        }

        // Requests can select a tab, never approve a repair or supply paths.
        protected override void WndProc(ref Message m) {
            if (m.Msg == Start.SelectTool && Shared && Interactive) {
                int request = unchecked((int)m.WParam.ToInt64());
                if (working || checking || request < 1 || request > 5) return;
                if (request <= 2) {
                    if (request == 2 && !launchArgs.Contains("--recording"))
                        launchArgs = launchArgs.Concat(new[] {"--recording"}).ToArray();
                } else {
                    NoteAtlasFailure(request, unchecked((int)m.LParam.ToInt64()));
                }
                viewingAtlas = request >= 3;
                Recheck(viewingAtlas);
                return;
            }
            base.WndProc(ref m);
        }

        void ChooseTool(bool selectAtlas) {
            if (working || checking || !Shared || viewingAtlas == selectAtlas) return;
            viewingAtlas = selectAtlas;
            Present(viewingAtlas ? atlas : sword);
        }

        void Present(Report report) {
            bool reading = raw != null && raw.Visible;
            if (viewingAtlas) atlas = report; else sword = report;
            if (Shared) {
                swordTab.Display("誓约胜利之剑", sword, !viewingAtlas, body, strong);
                atlasTab.Display("全收集图鉴", atlas, viewingAtlas, body, strong);
            }
            current = report;
            string heading, instruction;
            status = Summary(report, viewingAtlas, out heading, out instruction);
            if (Shared && status == State.Good) {
                if (atlas.Severity == State.Good && sword.Severity == State.Good) {
                    heading = "两款工具的启动组件均正常";
                    instruction = "点击上方名称查看明细。使用时，请双击对应的启动程序。";
                } else if (!viewingAtlas) {
                    heading = "誓约胜利之剑启动组件正常";
                }
            }
            title.Text = heading;
            title.ForeColor = Accent(status);
            banner.BackColor = Tint(status);
            badge.AccessibleName = Status(status);
            badge.Invalidate();
            hint.Text = Legacy ? "请确认本包来自 Eeraphk / DS3_Covenant_Plan 官方发布页。来源不明请取消。" : instruction;
            scope.Text = "仅解除下方 " + report.Blocked + " 个受限组件的下载限制，保留文件内容、设置和进度。";
            int flagged = report.Rows.Count(row => row.Status != State.Good);
            string count = flagged == 0 ? report.Rows.Count + " 项通过" : flagged + " 项需关注";
            stats.Text = count + "    ·    耗时 " + report.Elapsed + " 毫秒";
            note.Text = Legacy ? "仅修复所选旧版" : "只读检查，不修改文件";
            if (ShowSource) {
                action.Text = "修复并启动";
                hint.Text = viewingAtlas
                    ? "仅补齐下方 " + report.Blocked + " 个缺失文件并打开图鉴。不会覆盖已有文件，请先核实来源。"
                    : "只解除下方 " + report.Blocked + " 个组件的下载限制，保留设置和进度。来源不明请勿修复。";
                note.Text = "请先核对来源";
            }
            source.Checked = false;
            source.Visible = ShowSource;
            action.Visible = HasAction;
            UpdateAction();
            copy.Text = "复制诊断";
            area.SuspendLayout();
            if (grid != null) grid.Dispose();
            if (raw != null) { raw.Dispose(); raw = null; }
            grid = new Results(report, strong, Px);
            area.Controls.Add(grid);
            area.ResumeLayout(true);
            ShowRaw(reading);
            Arrange();
            monitor.Enabled = refreshable && !working && !viewingAtlas && current.Blocked > 0;
        }

        async void Recheck(bool redirectedAtlas = false) {
            if (checking || !refreshable || working) return;
            checking = true;
            bool refreshed = false;
            monitor.Stop();
            swordTab.Enabled = atlasTab.Enabled = false;
            source.Checked = false;
            source.Enabled = action.Enabled = refresh.Enabled = false;
            stats.Text = "正在复查…";
            try {
                var latest = await Task.Run(() => new {
                    Sword = StartupHealth.Recheck(),
                    Atlas = Shared ? AtlasHealth.Inspect() : null
                });
                if (IsDisposed || Disposing) return;
                sword = latest.Sword;
                atlas = latest.Atlas;
                if (Shared && atlasFailure != null) {
                    if (atlas.Healthy && redirectedAtlas)
                        atlas.AddFailure("图鉴未能启动，请查看原文和系统提示", atlasFailure);
                    else atlas.Text += Environment.NewLine + atlasFailure + Environment.NewLine;
                }
                var newer = viewingAtlas ? atlas : sword;
                bool repaired = !viewingAtlas && current.Blocked > 0 && newer.Healthy;
                Present(newer);
                refreshed = true;
                result = null;
                if (Direct) close.Text = newer.CanRepair ? "取消" : "关闭";
                if (repaired) {
                    note.Text = "下载限制已解除";
                    if (status == State.Good) hint.Text = "原先受限的文件均可加载。请从主程序启动。";
                }
            } catch (Exception) {
                if (!IsDisposed) {
                    stats.Text = "复查未完成，仍显示上次结果";
                    note.Text = "请重新检查";
                    return;
                }
            } finally {
                checking = false;
                if (!IsDisposed) {
                    swordTab.Enabled = atlasTab.Enabled = true;
                    refresh.Enabled = true;
                    source.Enabled = refreshed;
                    if (refreshed) UpdateAction();
                }
            }
        }

        void ShowRaw(bool visible) {
            if (visible && raw == null) raw = Original(current, area);
            if (raw != null) raw.Visible = visible;
            grid.Visible = !visible;
            section.Text = visible ? "诊断原文" : "检查明细";
            toggle.Text = visible ? "返回明细" : "查看原文";
            if (visible) {
                raw.BringToFront();
                raw.Select(0,0);
                raw.ScrollToCaret();
            } else grid.ClearSelection();
        }

        void Arrange() {
            int w = ClientSize.Width, h = ClientSize.Height, pad = Px(20);
            int tabs = Shared ? Px(46) : 0;
            if (Shared) {
                swordTab.SetBounds(0, 0, w/2, tabs);
                atlasTab.SetBounds(w/2, 0, w-w/2, tabs);
            }
            int height = Px(Legacy ? 123 : 89), top = height + tabs;
            banner.SetBounds(0, tabs, w, height);
            progress.SetBounds(0, top-Px(4), w, Px(4));
            badge.SetBounds(pad, (height-Px(43))/2, Px(43), Px(43));
            title.SetBounds(Px(76), Px(12), w-Px(90), Px(34));
            hint.SetBounds(Px(77), Px(44), w-Px(93), Px(34));
            scope.SetBounds(Px(77), Px(76), w-Px(93), Px(34));
            section.SetBounds(pad, top, Px(115), Px(47));
            int rightEdge = w-pad-(refreshable ? Px(94) : 0);
            stats.SetBounds(rightEdge-Px(264), top, Px(264), Px(47));
            refresh.SetBounds(w-pad-Px(83), top+Px(7), Px(83), Px(33));
            area.SetBounds(pad, top+Px(47), w-2*pad, h-top-Px(ShowSource ? 148 : 111));
            source.SetBounds(pad+Px(1), h-Px(97), w-2*pad-Px(1), Px(43));
            int y = h-Px(49), right = w-pad;
            close.SetBounds(right-Px(84), y, Px(84), Px(34));
            right -= Px(94);
            action.SetBounds(right-Px(140), y, Px(140), Px(34));
            if (HasAction) right -= Px(150);
            copy.SetBounds(right-Px(94), y, Px(94), Px(34));
            toggle.SetBounds(right-Px(191), y, Px(86), Px(34));
            note.SetBounds(pad, y, Math.Max(0, right-Px(191)-pad), Px(34));
        }

        void Working(string message) {
            if (!working || IsDisposed || Disposing || (opening != null && opening.Cancel)) return;
            title.Text = message;
            hint.Text = opening == null ? "只处理刚才核对的组件，请稍候。" : "组件已通过复查，正在等待主界面就绪。";
            note.Text = opening == null ? "正在处理" : "修复已完成";
        }

        void Problem(Report report, string heading, int code) {
            Present(report);
            result = code;
            title.Text = heading;
            close.Text = "关闭";
            if (viewingAtlas) {
                if (report.Healthy) {
                    title.Text = "图鉴启动组件正常";
                    hint.Text = "已复查，无需补齐。请双击「启动全收集图鉴.exe」。";
                    result = null;
                } else if (report.CanRepair) {
                    hint.Text = "请核对下方剩余文件、写入权限和系统安全提示。没有覆盖已有文件。";
                }
                return;
            }
            if (code == 13 && report.Healthy) {
                hint.Text = "复查时已无受限组件，请从主程序启动。";
                note.Text = "已重新检查";
                return;
            }
            status = report.Invalid ? State.Error : State.Restricted;
            title.ForeColor = Accent(status);
            banner.BackColor = Tint(status);
            badge.AccessibleName = Status(status);
            badge.Invalidate();
            if (report.CanRepair)
                hint.Text = "请重新核对下方 " + report.Blocked + " 个受限组件和官方来源。详情见「查看原文」。";
            else if (code != 13)
                hint.Text = "组件已修复，但主界面没有打开。请查看下方异常项或复制诊断。";
        }

        async void RepairSelected() {
            if (!ShowSource || !source.Checked || checking || working || !action.Enabled) return;
            var approved = current;
            working = true;
            monitor.Stop();
            swordTab.Enabled = atlasTab.Enabled = false;
            source.Enabled = refresh.Enabled = action.Enabled = close.Enabled = false;
            progress.Visible = true;
            progress.BringToFront();
            CancelButton = null;
            AcceptButton = null;
            Working("正在核对文件…");
            var messages = new Progress<string>(Working);
            System.Threading.Mutex gate = null;
            try {
                // A direct start already holds the launch lock. An independent
                // inspection must not block other launches until the actual click.
                if (!viewingAtlas && !Direct && (gate = Start.TryStart()) == null) {
                    Present(approved);
                    hint.Text = "工具正在运行或启动。请先关闭已有主窗口，再重新检查。";
                    return;
                }
                var repaired = await Task.Run(() => viewingAtlas
                    ? AtlasHealth.Restore(approved, messages)
                    : StartupHealth.RepairInPlace(approved, messages));
                if (IsDisposed || Disposing) return;
                if (repaired.Problem != null) {
                    Problem(repaired.Report, repaired.Problem, 13);
                    return;
                }
                Present(repaired.Report);
                if (viewingAtlas) {
                    atlasFailure = null;
                    source.Enabled = action.Enabled = false;
                    title.Text = "正在打开全收集图鉴…";
                    hint.Text = "文件已补齐并通过复查，正在等待图鉴窗口。";
                    string error = await Task.Run(() => AtlasHealth.OpenVerified());
                    if (error != null) {
                        atlas.AddFailure("未能打开图鉴，请查看原文", error);
                        Problem(atlas, "已修复，图鉴启动失败", 13);
                        return;
                    }
                    sword = await Task.Run(() => StartupHealth.Recheck());
                    if (!sword.Healthy) {
                        result = null;
                        viewingAtlas = false;
                        close.Text = Direct ? "取消" : "关闭";
                        Present(sword);
                        return;
                    }
                    result = 0;
                    working = false;
                    DialogResult = DialogResult.OK;
                    return;
                }
                opening = new Start.LaunchStatus { Progress = messages };
                close.Text = "取消启动";
                close.Enabled = true;
                CancelButton = close;
                // This button cancels the startup handshake. It must not
                // dismiss the form before the launcher has acknowledged it.
                close.DialogResult = DialogResult.None;
                Working("正在打开誓约胜利之剑…");
                int exit = await Task.Run(() => Start.Launch(launchArgs, repaired.Report.Text, opening));
                if (IsDisposed || Disposing) return;
                if (exit == 0 && Shared) {
                    // The other tool still owns a separate decision. Keep the
                    // report open if there is another launch problem to solve.
                    close.Enabled = false;
                    atlas = await Task.Run(() => AtlasHealth.Inspect());
                    if (IsDisposed || Disposing) return;
                    if (!atlas.Healthy) {
                        result = null;
                        viewingAtlas = true;
                        close.Text = "关闭";
                        Present(atlas);
                        return;
                    }
                }
                if (exit == 0 || exit == 12 || exit == 14) {
                    result = exit;
                    working = false;
                    DialogResult = exit == 0 ? DialogResult.OK : DialogResult.Cancel;
                    return;
                }
                repaired.Report.AddFailure("主界面启动失败，请查看原文", opening.Error ?? "窗口未完成加载");
                Problem(repaired.Report, "已修复，主界面启动失败", exit);
            } catch (Exception ex) {
                if (!IsDisposed) {
                    var failure = new Report(new StartupHealth.Report());
                    failure.AddFailure("请重新检查文件、权限和启动状态", "启动检查 0x" + ex.HResult.ToString("X8"));
                    Problem(failure, "操作未完成，请重新检查", 13);
                }
            } finally {
                if (gate != null) gate.Dispose();
                working = false;
                opening = null;
                if (!IsDisposed && DialogResult == DialogResult.None) {
                    progress.Visible = false;
                    swordTab.Enabled = atlasTab.Enabled = true;
                    source.Enabled = refresh.Enabled = close.Enabled = true;
                    CancelButton = close;
                    close.DialogResult = DialogResult.Cancel;
                    AcceptButton = close;
                    UpdateAction();
                    monitor.Enabled = refreshable && !viewingAtlas && current.Blocked > 0;
                    close.Focus();
                }
            }
        }

        void RequestCancel() {
            if (opening == null) return;
            opening.Cancel = true;
            close.Enabled = false;
            title.Text = "正在取消启动…";
        }

        protected override void OnFormClosing(FormClosingEventArgs e) {
            if (working && (e.CloseReason == CloseReason.UserClosing || e.CloseReason == CloseReason.None)) {
                e.Cancel = true;
                DialogResult = DialogResult.None;
                RequestCancel();
                return;
            }
            base.OnFormClosing(e);
        }

        protected override void Dispose(bool disposing) {
            if (disposing) {
                monitor.Dispose();
            }
            base.Dispose(disposing);
            if (disposing) {
                if (icon != null) icon.Dispose();
                body.Dispose();
                strong.Dispose();
                large.Dispose();
            }
        }
    }
}
