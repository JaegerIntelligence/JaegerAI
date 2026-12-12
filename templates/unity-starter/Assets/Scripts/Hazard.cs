using UnityEngine;

// An enemy or danger. Touching it loses the game (or only respawns the player when loseOnTouch is false).
// With patrolTo set, it moves back and forth between its start and that point. No tags needed.
public class Hazard : MonoBehaviour
{
    public Vector3 patrolTo;
    public bool patrols;
    public float speed = 3f;
    public bool loseOnTouch = true;

    Vector3 start;

    void Start()
    {
        start = transform.position;
    }

    void Update()
    {
        if (!patrols) return;
        float t = Mathf.PingPong(Time.time * speed / Mathf.Max(0.01f, Vector3.Distance(start, patrolTo)), 1f);
        transform.position = Vector3.Lerp(start, patrolTo, t);
    }

    void OnTriggerEnter(Collider other)
    {
        PlayerController player = other.GetComponentInParent<PlayerController>();
        if (player == null) return;
        if (loseOnTouch && GameManager.Instance != null) GameManager.Instance.Lose("Caught!");
        else player.Respawn();
    }
}
