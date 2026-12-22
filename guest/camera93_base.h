#ifndef IFZ_CAMERA93_BASE_H
#define IFZ_CAMERA93_BASE_H

#include <ecam.h>

// The PDK introduces CCameraPlugin as the friend that can construct CCamera.
// The provider implements the original N93 API, with no newer plugin state.
#ifdef IFZ_CAMERA_PDK
inline CCamera::CCamera() {}
class CCameraPlugin : public CCamera {};
typedef CCameraPlugin CPhoneCameraBase;
#else
typedef CCamera CPhoneCameraBase;
#endif

#endif
