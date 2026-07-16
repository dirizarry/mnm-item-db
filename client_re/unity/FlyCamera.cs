// FlyCamera.cs -- free-fly / walk camera for exploring reconstructed M&M zone scenes.
//
// This is the ONLY custom code in the local "world explorer" workflow. The zone scenes
// themselves are reconstructed by AssetRipper from your own game install (see
// client_re/WORLD-EXPLORER.md). This script just gives you a controllable camera so you
// can fly or walk around them in the Unity 6 Editor / Play mode.
//
// SETUP
//   1. Drop this file anywhere under the reconstructed Unity project's Assets/ folder.
//   2. Create an empty GameObject (or use the scene's Main Camera) and add this component
//      plus a Camera component.
//   3. Press Play. Hold RIGHT MOUSE to look; WASD to move; see controls below.
//
// CONTROLS
//   Hold Right Mouse  : look around (cursor locks while held)
//   W / A / S / D     : move horizontally (relative to view)
//   Space / Ctrl      : move up / down (fly mode)
//   Left Shift        : sprint (x SprintMultiplier)
//   Mouse Wheel       : adjust move speed on the fly
//   G                 : toggle Fly <-> Walk (Walk applies gravity + keeps you grounded)
//   Esc               : release cursor
//
// SCALE NOTE
//   M&M zones use a very large world-coordinate space (bounding boxes in the tens of
//   thousands of units -- see data/client/geometry/*.json). MoveSpeed and the camera's
//   Far clip plane default high here; tune MoveSpeed / Camera.farClipPlane to the zone.

using UnityEngine;

[RequireComponent(typeof(Camera))]
public class FlyCamera : MonoBehaviour
{
    [Header("Movement")]
    [Tooltip("Base movement speed in world units/second. Zones are large -- raise if you crawl.")]
    public float MoveSpeed = 200f;
    [Tooltip("Speed multiplier while Left Shift is held.")]
    public float SprintMultiplier = 4f;
    [Tooltip("How fast the mouse wheel scales MoveSpeed.")]
    public float WheelSensitivity = 0.15f;
    public float MinSpeed = 5f;
    public float MaxSpeed = 5000f;

    [Header("Look")]
    [Tooltip("Mouse look sensitivity (degrees per pixel-ish).")]
    public float LookSensitivity = 2.5f;
    [Tooltip("Clamp vertical look to avoid flipping over the poles.")]
    public float MaxPitch = 89f;

    [Header("Walk mode")]
    [Tooltip("Start in Walk mode (gravity + ground snap) instead of free Fly.")]
    public bool WalkMode = false;
    [Tooltip("Gravity acceleration applied in Walk mode (units/s^2).")]
    public float Gravity = 250f;
    [Tooltip("Upward jump velocity in Walk mode (Space).")]
    public float JumpSpeed = 120f;
    [Tooltip("Capsule-ish ground probe distance for snapping to terrain in Walk mode.")]
    public float GroundProbe = 5f;
    [Tooltip("Eye height kept above the ground in Walk mode.")]
    public float EyeHeight = 80f;

    float _yaw;
    float _pitch;
    float _verticalVel;   // for Walk-mode gravity
    bool _looking;

    void Start()
    {
        Vector3 e = transform.eulerAngles;
        _yaw = e.y;
        _pitch = e.x;
        // Generous far plane so distant terrain doesn't clip out in these big zones.
        var cam = GetComponent<Camera>();
        if (cam != null)
        {
            cam.nearClipPlane = Mathf.Max(cam.nearClipPlane, 0.5f);
            cam.farClipPlane = Mathf.Max(cam.farClipPlane, 100000f);
        }
    }

    void Update()
    {
        HandleLookToggle();
        if (_looking) HandleLook();
        HandleSpeedScroll();

        if (Input.GetKeyDown(KeyCode.G))
        {
            WalkMode = !WalkMode;
            _verticalVel = 0f;
        }

        if (WalkMode) UpdateWalk();
        else UpdateFly();
    }

    void HandleLookToggle()
    {
        if (Input.GetMouseButtonDown(1))
        {
            _looking = true;
            Cursor.lockState = CursorLockMode.Locked;
            Cursor.visible = false;
        }
        if (Input.GetMouseButtonUp(1) || Input.GetKeyDown(KeyCode.Escape))
        {
            _looking = false;
            Cursor.lockState = CursorLockMode.None;
            Cursor.visible = true;
        }
    }

    void HandleLook()
    {
        _yaw += Input.GetAxisRaw("Mouse X") * LookSensitivity;
        _pitch -= Input.GetAxisRaw("Mouse Y") * LookSensitivity;
        _pitch = Mathf.Clamp(_pitch, -MaxPitch, MaxPitch);
        transform.rotation = Quaternion.Euler(_pitch, _yaw, 0f);
    }

    void HandleSpeedScroll()
    {
        float wheel = Input.GetAxis("Mouse ScrollWheel");
        if (Mathf.Abs(wheel) > 0.0001f)
        {
            MoveSpeed *= 1f + wheel * (WheelSensitivity / 0.1f);
            MoveSpeed = Mathf.Clamp(MoveSpeed, MinSpeed, MaxSpeed);
        }
    }

    float CurrentSpeed =>
        MoveSpeed * (Input.GetKey(KeyCode.LeftShift) ? SprintMultiplier : 1f);

    // Horizontal WASD intent in world space (yaw only, so Walk mode stays level).
    Vector3 PlanarInput()
    {
        float x = Input.GetAxisRaw("Horizontal");   // A/D
        float z = Input.GetAxisRaw("Vertical");     // W/S
        Vector3 fwd = Quaternion.Euler(0f, _yaw, 0f) * Vector3.forward;
        Vector3 right = Quaternion.Euler(0f, _yaw, 0f) * Vector3.right;
        Vector3 dir = fwd * z + right * x;
        return dir.sqrMagnitude > 1f ? dir.normalized : dir;
    }

    void UpdateFly()
    {
        // Fly uses full camera orientation so W follows where you're looking.
        float x = Input.GetAxisRaw("Horizontal");
        float z = Input.GetAxisRaw("Vertical");
        Vector3 dir = transform.forward * z + transform.right * x;
        if (Input.GetKey(KeyCode.Space)) dir += Vector3.up;
        if (Input.GetKey(KeyCode.LeftControl)) dir -= Vector3.up;
        if (dir.sqrMagnitude > 1f) dir.Normalize();
        transform.position += dir * CurrentSpeed * Time.deltaTime;
    }

    void UpdateWalk()
    {
        Vector3 move = PlanarInput() * CurrentSpeed * Time.deltaTime;
        transform.position += move;

        // Gravity + jump.
        _verticalVel -= Gravity * Time.deltaTime;
        if (Input.GetKeyDown(KeyCode.Space)) _verticalVel = JumpSpeed;
        transform.position += Vector3.up * _verticalVel * Time.deltaTime;

        // Snap to terrain below: raycast down and keep EyeHeight above the hit.
        Vector3 origin = transform.position + Vector3.up * GroundProbe;
        if (Physics.Raycast(origin, Vector3.down, out RaycastHit hit,
                            GroundProbe + EyeHeight * 4f))
        {
            float targetY = hit.point.y + EyeHeight;
            if (transform.position.y <= targetY)
            {
                transform.position = new Vector3(transform.position.x, targetY, transform.position.z);
                if (_verticalVel < 0f) _verticalVel = 0f;
            }
        }
    }

    void OnGUI()
    {
        GUI.Label(new Rect(10, 10, 600, 20),
            $"[{(WalkMode ? "WALK" : "FLY")}]  speed {MoveSpeed:0}  " +
            "| RMB look  WASD move  Space/Ctrl up/down  Shift sprint  Wheel speed  G toggle");
    }
}
