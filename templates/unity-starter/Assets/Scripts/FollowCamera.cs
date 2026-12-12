using UnityEngine;

// Follows the target from behind and above. Hold the right mouse button and move the mouse to look around.
public class FollowCamera : MonoBehaviour
{
    public Transform target;
    public float distance = 9f;
    public float height = 5f;
    public float smooth = 8f;
    public float orbitSpeed = 3f;

    float yaw;

    void LateUpdate()
    {
        if (target == null) return;
        if (Input.GetMouseButton(1)) yaw += Input.GetAxis("Mouse X") * orbitSpeed;
        Quaternion around = Quaternion.Euler(0f, yaw, 0f);
        Vector3 wanted = target.position + around * new Vector3(0f, height, -distance);
        transform.position = Vector3.Lerp(transform.position, wanted, smooth * Time.deltaTime);
        transform.LookAt(target.position + Vector3.up * 1f);
    }
}
