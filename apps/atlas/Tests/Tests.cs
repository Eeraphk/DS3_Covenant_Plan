using System;
using System.IO;
using System.Linq;
using System.Threading;
using System.Diagnostics;
using System.Text;

namespace EmberAtlas
{
    internal static partial class Tests
    {
        static int passed;
        static void Check(bool condition, string name)
        {
            if (!condition) throw new Exception("FAIL " + name);
            Console.WriteLine("PASS " + name);
            passed++;
        }
        static void Fails(Action action, string name)
        {
            try { action(); }
            catch (Exception ex) when (ex is IOException || ex is InvalidDataException ||
                                       ex is OperationCanceledException || ex is UnauthorizedAccessException)
            { Check(true, name); return; }
            throw new Exception("Not blocked: " + name);
        }
        static void BackupTests(string root)
        {
            var fakeProcesses = new System.Collections.Generic.Dictionary<uint,string> {{0,"Idle"},{20,"AtlasTests.exe"}};
            Fails(() => Guard.Check(100,fakeProcesses),"sandbox hides system and shell");
            fakeProcesses[4]="System";
            Fails(() => Guard.Check(100,fakeProcesses),"shell PID missing");
            fakeProcesses[100]="explorer.exe";
            Guard.Check(100,fakeProcesses);
            fakeProcesses[200]="DARKSOULSIII.EXE";
            Fails(() => Guard.Check(100,fakeProcesses),"case-insensitive desktop guard");
            Guard.Check(100,fakeProcesses,true);
            Fails(()=>Guard.Check(0,fakeProcesses,true),"manual game copy still requires complete desktop");
            var slot = Directory.CreateDirectory(Path.Combine(root, "fake")).FullName;
            var src = Path.Combine(slot, Backup.Filename);
            string dest = Path.Combine(root, "备份");
            var original = new byte[9307472];
            new Random(789).NextBytes(original);
            File.WriteAllBytes(src, original);
            File.SetAttributes(src, FileAttributes.ReadOnly);
            var initial = File.GetLastWriteTimeUtc(src);
            var token = CancellationToken.None;
            Action<string> ignore = s => {};
            Action block = () => {throw new IOException("mock game");};
            var b = new Backup(() => {}, p => long.MaxValue, ignore);
            Check(File.Exists(Backup.ValidateLocal(src)), "temporary test path is a valid local file");
            Fails(() => new Backup(block, p => long.MaxValue, ignore).Create(src, dest, token, ignore), "running game");
            Check(!Directory.Exists(dest), "no side effects before game check");
            Fails(() => b.Create(src, Path.Combine(slot, "nested"), token, ignore), "under save directory");
            Fails(() => b.Create(src, Backup.GameRoot, token, ignore), "game root");
            Fails(() => b.Create(src, @"\\server\remote", token, ignore), "network path");
            Fails(() => b.Create(src, dest+":stream", token, ignore), "alternate data stream");
            Fails(() => b.Create(src, Path.Combine(dest,"..","fake","hidden"),token,ignore), "canonical save subfolder");
            Fails(() => b.Create(src, dest+"*",token,ignore), "invalid target");
            Fails(() => new Backup(() => {}, p => 1, ignore).Create(src,dest,token,ignore), "low space");
            Fails(() => new Backup(() => {}, p => long.MaxValue, path => {throw new IOException("interrupt");})
                  .Create(src,dest,token,ignore), "interruption");
            Fails(() => new Backup(() => {}, p => long.MaxValue, path => File.WriteAllBytes(path,new byte[100]))
                  .Create(src,dest,token,ignore), "corrupt temporary file");
            var cts = new CancellationTokenSource();
            Fails(() => new Backup(() => {}, p => long.MaxValue, p => cts.Cancel()).Create(src,dest,cts.Token,ignore), "cancel");
            int checks = 0;
            Fails(() => new Backup(() => {if (++checks == 3) block();}, p => long.MaxValue, ignore)
                  .Create(src,dest,token,ignore), "game reopened");
            Check(Directory.GetFiles(dest).Length == 0, "aborted backups never published");
            Snapshot first;
            using (var locked = File.Open(src,FileMode.Open,FileAccess.Read,FileShare.Read))
                first = b.Create(src,dest,token,ignore);
            var second = b.Create(src,dest,token,ignore);
            Check(!first.Reused && second.Reused && first.Path == second.Path &&
                Directory.GetFiles(dest).Length == 1 && second.Bytes.SequenceEqual(original), "verified deduplication");
            File.WriteAllBytes(first.Path, new byte[120]);
            Fails(() => b.Create(src,dest,token,ignore), "damaged previous backup");
            Check(new FileInfo(first.Path).Length == 120, "no replacement");
            Check(File.GetLastWriteTimeUtc(src) == initial && File.ReadAllBytes(src).SequenceEqual(original)
                && File.GetAttributes(src).HasFlag(FileAttributes.ReadOnly), "original unchanged and read-only");
            File.SetAttributes(src, FileAttributes.Normal);
            Fails(()=>new Backup(()=>{},p=>long.MaxValue,path=>{
                var metadata=File.GetLastWriteTimeUtc(src);
                var simulated=(byte[])original.Clone();
                simulated[177]^=3;
                File.WriteAllBytes(src,simulated);
                File.SetLastWriteTimeUtc(src,metadata);
            }).Create(src,dest,token,ignore),"different simultaneous saves with identical timestamps and lengths");
            Check(Directory.GetFiles(dest).Length==1,"mismatched temporary copies removed");
            File.WriteAllBytes(src, new byte[1000]);
            Fails(() => new Backup(() => {}, p => long.MaxValue, p => File.WriteAllBytes(src, new byte[992]))
                  .Create(src,dest,token,ignore), "concurrent save");
            Check(Directory.GetFiles(dest).Length == 1, "concurrent save not published");
            WorkflowTests(root);
        }

        static void WorkflowTests(string root)
        {
            var fake=Path.Combine(root,"fake","input.sl2");
            var target=Path.Combine(root,"checked");
            var expected=Fixture();
            File.WriteAllBytes(fake,expected);
            var stamp=File.GetLastWriteTimeUtc(fake);
            var token=CancellationToken.None;
            Action<string> ignore=s=>{};
            var backup=new Backup(()=>{},p=>long.MaxValue,ignore);
            var sw=Stopwatch.StartNew();
            var output=new Scan(fake,target,token,ignore,backup,()=>{});
            Console.WriteLine("Local mock backup, sync, recheck and parse: {0} ms",sw.ElapsedMilliseconds);
            Check(output.Players.Count==2 && !output.Reused && File.Exists(output.VerifiedPath) &&
                File.ReadAllBytes(output.VerifiedPath).SequenceEqual(expected),"full pipeline, copy is the original ciphertext");
            var second=new Scan(fake,target,token,ignore,backup,()=>{});
            Check(second.Reused && Directory.GetFiles(target).Length==1 &&
                output.VerifiedPath==second.VerifiedPath && File.ReadAllBytes(fake).SequenceEqual(expected) &&
                File.GetLastWriteTimeUtc(fake)==stamp,"repeat scan, one file, source bytes and timestamp unchanged");
            int attempts=0;
            Fails(()=>new Scan(fake,target,token,ignore,backup,()=>{
                if(++attempts==2) throw new IOException("mock restart");
            }),"game returned during decode, result withheld");
            var cancel=new CancellationTokenSource();
            Fails(()=>new Scan(fake,target,cancel.Token,s=>{if(s.Contains("正在读取副本")) cancel.Cancel();},
                backup,()=>{}),"cancel after verified backup");
            Check(Directory.GetFiles(target).Length==1,"cancel retains verified copy");
            File.WriteAllBytes(fake,new byte[200]);
            Fails(()=>new Scan(fake,target,token,ignore,backup,()=>{}),"bad format after backup");
            Check(Directory.GetFiles(target).Length==2 && File.ReadAllBytes(output.VerifiedPath).SequenceEqual(expected),
                "different input retained, first copy never replaced");
        }

        static partial void Additional();
        [STAThread]
        public static int Main(string[] args)
        {
            if(args.Length==3 && args[0]=="--item-icon")
            {
                ItemIcon(args[1],args[2]);
                return 0;
            }
            if (args.Length==1 && args[0]=="--mock-preview")
            {
                var roster=Reader.Read(Fixture(true),CancellationToken.None);
                Reader.Note(roster[0],0x40000177,"背包",12);
                Reader.Note(roster[0],0x40000177,"仓库",5);
                InventoryPreview.Publish(InventoryPreview.Encode(roster,new DateTime(2026,12,12,12,30,0)));
                return 0;
            }
            Guid testId;
            if(args.Length==2 && args[0]=="--mock-handoff" && Guid.TryParseExact(args[1],"N",out testId))
            {
                var one=Reader.Read(Fixture(),CancellationToken.None)[0];
                Reader.Note(one,0x40000177,"背包",12);
                Reader.Note(one,0x40000177,"仓库",5);
                byte[] request=SwordLink.Request(one,new DateTime(2026,12,12,12,30,0),"sunlight");
                return SwordLink.Deliver(request,CancellationToken.None,@"Local\AtlasTest."+testId.ToString("N"))==2 ? 0 : 1;
            }
            Console.OutputEncoding = Encoding.UTF8;
            try
            {
                string root = Path.Combine(Path.GetTempPath(),"EmberAtlas-Test-" + Guid.NewGuid().ToString("N"));
                try { BackupTests(root); JourneyTests(root); }
                finally
                {
                    if (Directory.Exists(root) && Path.GetDirectoryName(root).TrimEnd('\\') == Path.GetTempPath().TrimEnd('\\')
                        && Path.GetFileName(root).StartsWith("EmberAtlas-Test-"))
                    {
                        var simulated=Path.Combine(root,"fake",Backup.Filename);
                        if(File.Exists(simulated)) File.SetAttributes(simulated,FileAttributes.Normal);
                        Directory.Delete(root, true);
                    }
                }
                Additional();
                InventoryTests();
                if(args.Length==2 && args[0]=="--ui") Windows(args[1]);
                if(args.Length==2 && args[0]=="--make-icon") BrandIcon(args[1]);
                Console.WriteLine("Passed: " + passed);
                if (args.Length==1 && args[0]=="--guard")
                {
                    try { Guard.RequireExit(); Console.WriteLine("Clear"); }
                    catch(IOException e) { Console.WriteLine("Blocked: "+e.Message); }
                }
                if(args.Length==2 && args[0]=="--initial-folder")
                {
                    var path=Backup.ValidateLocal(args[1]);
                    Check(Directory.Exists(path), "chosen folder exists");
                    var old=Preferences.LastDirectory();
                    if(old=="") Preferences.Remember(path);
                    Check(String.Equals(Preferences.LastDirectory(),path,StringComparison.OrdinalIgnoreCase),
                        "user-selected backup preference verified");
                }
                if (args.Length == 2 && args[0] == "--first-backup")
                {
                    Guard.RequireExit();
                    var saves = Backup.Discover();
                    Check(saves.Length == 1, "single local save");
                    var sw = Stopwatch.StartNew();
                    var scan = new Scan(saves[0],args[1],CancellationToken.None,Console.WriteLine);
                    Console.WriteLine("Verified {0} bytes in {1} ms. Reused = {2}",new FileInfo(scan.VerifiedPath).Length,
                        scan.Elapsed,scan.Reused);
                    Report(scan);
                    Console.WriteLine("End-to-end: {0} ms",sw.ElapsedMilliseconds);
                    VerifyUnchanged(saves[0],scan);
                }
                return 0;
            }
            catch(Exception ex) { Console.Error.WriteLine(ex); return 1; }
        }
    }
}
