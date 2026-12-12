using UnityEngine;

// Something to collect. Needs a trigger collider (GameBuilder.AddPickup sets it up). No tags needed.
public class Pickup : MonoBehaviour
{
    public int points = 1;
    public float spinSpeed = 90f;
    public float bobHeight = 0.15f;

    Vector3 start;

    void Start()
    {
        start = transform.position;
    }

    void Update()
    {
        transform.Rotate(0f, spinSpeed * Time.deltaTime, 0f, Space.World);
        transform.position = start + Vector3.up * Mathf.Sin(Time.time * 2f) * bobHeight;
    }

    void OnTriggerEnter(Collider other)
    {
        if (other.GetComponentInParent<PlayerController>() == null) return;
        if (GameManager.Instance != null) GameManager.Instance.Collect(points);
        Destroy(gameObject);
    }
}
