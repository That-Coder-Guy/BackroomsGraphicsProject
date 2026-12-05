using UnityEngine;
using UnityEngine.SceneManagement;

/// <summary>
/// First scene in the player, which loads the map named after -map on the command line
/// </summary>
public class Bootstrap : MonoBehaviour
{
    /// <summary>
    /// Called by Unity when the player starts. Loads the scene named after -map, or quits with exit
    /// code 2 when the argument is missing.
    /// </summary>
    void Start()
    {
        var args = System.Environment.GetCommandLineArgs();
        for (int i = 0; i < args.Length - 1; i++)
            if (args[i] == "-map") { SceneManager.LoadScene(args[i + 1]); return; }
        Debug.LogError("No -map <tag> argument given");
        Application.Quit(2);
    }
}
