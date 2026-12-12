using UnityEngine;

// Third-person player: WASD or arrow keys move relative to the camera, Space jumps.
// Needs a CharacterController (GameBuilder.AddPlayer adds one).
[RequireComponent(typeof(CharacterController))]
public class PlayerController : MonoBehaviour
{
    public float moveSpeed = 6f;
    public float turnSpeed = 12f;
    public float jumpHeight = 1.4f;
    public float gravity = -20f;
    public float fallLimit = -10f;

    CharacterController controller;
    Vector3 velocity;
    Vector3 start;

    void Start()
    {
        controller = GetComponent<CharacterController>();
        start = transform.position;
    }

    void Update()
    {
        if (GameManager.Instance != null && GameManager.Instance.Over) return;

        Vector3 input = new Vector3(Input.GetAxisRaw("Horizontal"), 0f, Input.GetAxisRaw("Vertical"));
        input = Vector3.ClampMagnitude(input, 1f);
        Transform cam = Camera.main != null ? Camera.main.transform : null;
        Vector3 forward = cam != null ? Vector3.ProjectOnPlane(cam.forward, Vector3.up).normalized : Vector3.forward;
        Vector3 right = cam != null ? Vector3.ProjectOnPlane(cam.right, Vector3.up).normalized : Vector3.right;
        Vector3 move = forward * input.z + right * input.x;

        if (move.sqrMagnitude > 0.001f)
        {
            Quaternion facing = Quaternion.LookRotation(move);
            transform.rotation = Quaternion.Slerp(transform.rotation, facing, turnSpeed * Time.deltaTime);
        }

        if (controller.isGrounded && velocity.y < 0f) velocity.y = -2f;
        if (controller.isGrounded && Input.GetButtonDown("Jump")) velocity.y = Mathf.Sqrt(jumpHeight * -2f * gravity);
        velocity.y += gravity * Time.deltaTime;

        controller.Move((move * moveSpeed + velocity) * Time.deltaTime);

        if (transform.position.y < fallLimit) Respawn();
    }

    public void Respawn()
    {
        controller.enabled = false;
        transform.position = start;
        velocity = Vector3.zero;
        controller.enabled = true;
    }
}
