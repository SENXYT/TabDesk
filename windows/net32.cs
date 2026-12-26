// Startet ein .NET-Programm als 32-Bit-Programm: net32.exe PROGRAMM [Argumente]
// Hangover würde „AnyCPU“-Programme sonst als 64-Bit starten, und dort stürzte .NET im Test ab.
// Ohne Angabe prüft es nur, ob .NET läuft. Bauen: siehe bauen.sh
using System;
using System.IO;

static class Net32
{
    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length == 0)
        {
            Console.WriteLine("TabDesk-Test .NET {0} Bit ok", IntPtr.Size * 8);
            return 0;
        }
        string program = Path.GetFullPath(args[0]);
        var setup = new AppDomainSetup { ApplicationBase = Path.GetDirectoryName(program), ConfigurationFile = program + ".config", ApplicationName = Path.GetFileName(program) };
        string[] rest = new string[args.Length - 1];
        Array.Copy(args, 1, rest, 0, rest.Length);
        return AppDomain.CreateDomain(Path.GetFileName(program), null, setup).ExecuteAssembly(program, rest);
    }
}
