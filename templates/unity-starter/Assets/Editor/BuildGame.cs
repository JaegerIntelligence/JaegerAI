using System;
using System.IO;
using UnityEditor;
using UnityEngine;

// Builds a Windows .exe. Run it after GameBuilder.BuildScene with:
//   & "<Unity.exe>" -batchmode -projectPath "<project>" -executeMethod BuildGame.Build -buildPath "<folder>" -logFile "<project>\build.log"
// Without -buildPath the game goes to <project>Build next to the project folder.
public static class BuildGame
{
    public static void Build()
    {
        try
        {
            string project = Path.GetDirectoryName(Application.dataPath);
            string folder = Argument("-buildPath") ?? project + "Build";
            Directory.CreateDirectory(folder);
            string exe = Path.Combine(folder, PlayerSettings.productName + ".exe");
            var options = new BuildPlayerOptions
            {
                scenes = new[] { GameBuilder.ScenePath },
                locationPathName = exe,
                target = BuildTarget.StandaloneWindows64,
                options = BuildOptions.None,
            };
            var report = BuildPipeline.BuildPlayer(options);
            bool ok = report.summary.result == UnityEditor.Build.Reporting.BuildResult.Succeeded;
            Debug.Log(ok ? "BUILDGAME: built " + exe : "BUILDGAME FAILED: " + report.summary.result);
            EditorApplication.Exit(ok ? 0 : 1);
        }
        catch (Exception error)
        {
            Debug.LogError("BUILDGAME FAILED: " + error);
            EditorApplication.Exit(1);
        }
    }

    static string Argument(string name)
    {
        string[] args = Environment.GetCommandLineArgs();
        for (int i = 0; i < args.Length - 1; i++)
            if (args[i] == name) return args[i + 1];
        return null;
    }
}
