# Hardware preparation

The physical backend uses an external camera and the provided Dobot-compatible
robot interface. It does not install instrumentation on the IVI system.
Set `ROBOT_IP` to your controller and configure camera dimensions for your setup.
The camera/robot entry point is `cockpitagent/agent.py`; the local controller is
`cockpitagent/hardware/robot_controller.py`. Hardware commands are never part of the default tests.

Run the interactive calibration program from `cockpitagent/hardware/`, after configuring the root
`.env` and preparing your camera, robot and calibration board:

```powershell
cd cockpitagent/hardware
python calibration.py
```

Its commands include vision calibration, tool calibration, offset adjustment and
boundary collection. Board parameters must match your physical board. Inspect the
on-screen menu and validate your own coordinates before a physical run.

Calibration creates local camera/hand-eye/tool data. The controller requires
`camera_intrinsics.json`, `image2tool.json`, and `POI.json` in `cockpitagent/hardware/`. Artificial
format examples are provided as `*.example.json`; do not rename these examples
to the runtime names or use their values to move hardware. Actual poses, screen
distance, homography and boundaries must come from your own measurements.

The Arduino/CAN and voice features of the broader platform are not requirements
for the camera-and-robot GUI method. They require separately configured hardware
if used. No serial or physical parking action is validated by an offline test.
