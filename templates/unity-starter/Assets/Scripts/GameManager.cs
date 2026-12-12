using UnityEngine;
using UnityEngine.SceneManagement;

// Score, timer, win and lose, restart with R, and the on-screen HUD. One per scene.
public class GameManager : MonoBehaviour
{
    public static GameManager Instance { get; private set; }

    public string title = "My Game";
    public int goal = 5;           // points needed to win
    public float timeLimit = 60f;  // seconds; 0 means no timer

    public int Score { get; private set; }
    public bool Over { get; private set; }
    float timeLeft;
    string message = "";

    void Awake()
    {
        Instance = this;
        Time.timeScale = 1f;
        timeLeft = timeLimit;
    }

    void Update()
    {
        if (Input.GetKeyDown(KeyCode.R)) SceneManager.LoadScene(SceneManager.GetActiveScene().buildIndex);
        if (Input.GetKeyDown(KeyCode.Escape)) Application.Quit();
        if (Over || timeLimit <= 0f) return;
        timeLeft -= Time.deltaTime;
        if (timeLeft <= 0f)
        {
            timeLeft = 0f;
            Lose("Time's up!");
        }
    }

    public void Collect(int points)
    {
        if (Over) return;
        Score += points;
        if (Score >= goal) Win();
    }

    public void Win()
    {
        End("You win!");
    }

    public void Lose(string why)
    {
        End(why);
    }

    void End(string text)
    {
        if (Over) return;
        Over = true;
        message = text;
        Time.timeScale = 0f;
    }

    void OnGUI()
    {
        GUIStyle style = new GUIStyle(GUI.skin.label) { fontSize = 28, fontStyle = FontStyle.Bold };
        style.normal.textColor = Color.white;
        GUI.Label(new Rect(20, 15, 600, 40), $"{title}   Score: {Score}/{goal}", style);
        if (timeLimit > 0f) GUI.Label(new Rect(Screen.width - 220, 15, 200, 40), $"Time: {Mathf.CeilToInt(timeLeft)}", style);
        if (!Over) return;
        GUIStyle big = new GUIStyle(style) { fontSize = 56, alignment = TextAnchor.MiddleCenter };
        big.normal.textColor = Color.white;
        GUI.Label(new Rect(0, Screen.height / 2 - 80, Screen.width, 80), message, big);
        GUIStyle hint = new GUIStyle(style) { fontSize = 26, alignment = TextAnchor.MiddleCenter };
        GUI.Label(new Rect(0, Screen.height / 2 + 10, Screen.width, 50), "Press R to play again", hint);
    }
}
