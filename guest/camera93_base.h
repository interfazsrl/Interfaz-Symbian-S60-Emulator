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

#ifdef IFZ_CAMERA_PDK
#include <ecam/ecamadvsettingsintf.h>
#include <ecam/mcameradirectviewfinder.h>
#include <ECamOrientationCustomInterface2.h>
#include <ECamUIOrientationOverrideCustomAPI.h>
#include <ecamusecasehintcustomapi.h>

// The FP2 camera UI asks for these interfaces before opening a viewfinder.
// Advertise only the fixed sensor's defaults and leave filters unavailable.
// The owning CCamera retains the interfaces until it is destroyed.
class TFixedSettings : public MCameraAdvancedSettings, public MCameraImageProcessing,
                       public MCameraDirectViewFinder, public MCameraUIOrientationOverride,
                       public MCameraUseCaseHint, public MCameraOrientation,
                       public MCameraAdvancedSettings3
    {
    typedef CCamera::CCameraAdvancedSettings A;
    typedef CCamera::CCameraDirectViewFinder D;
public:
    TInt iIndex;
    TBool iPaused;
    CCamera* iCamera;
    MCameraOrientation::TOrientation Orientation() const { return MCameraOrientation::EOrientation0; }
    void SetOrientationL(MCameraOrientation::TOrientation) {}
    TUint32 SupportedOrientations() const { return MCameraOrientation::EOrientation0; }
    // FP2 CamMojave uses the still-specific steps when applying the
    // last zoom level. A fixed sensor always has a 1x setting.
    void GetDigitalZoomStepsForStillL(RArray<TInt>& steps,TValueInfo& info,TInt,
                                      CCamera::TFormat,TBool& influence) const
        { influence=EFalse; GetDigitalZoomStepsL(steps,info); }
    void GetDigitalZoomStepsForVideoL(RArray<TInt>&,TValueInfo& info,TInt,TInt,
                                      CCamera::TFormat,TBool& influence,CCamera::TExposure) const
        { influence=EFalse; info=ENotActive; }
    void GetSupportedISORateTypeL(TInt& types) const { types=A::EISOAutoUnPrioritised; }
    void SetISORate(A::TISORateType,TInt) {}
    void GetISORateL(A::TISORateType& type,TInt& param,TInt& rate) const
        { type=A::EISOAutoUnPrioritised; param=rate=0; }
    void SetReferenceScreen(CWsScreenDevice&) {}
    void GetPreCaptureWarningSupportedL(A::TCameraMode,TInt& flags) const { flags=0; }
    void SubscribeToPreCaptureWarningL(TInt) {}
    void UnSubscribePreCaptureWarningL() {}
    void GetPreCaptureWarningL(TInt& warning) const { warning=0; }
    void GetSupportedAFAssistantLightL(TInt& modes) const { modes=0; }
    void GetAFAssistantLightL(A::TAFAssistantLight& light) const { light=static_cast<A::TAFAssistantLight>(0); }
    void SetAFAssistantLight(A::TAFAssistantLight) {}
    void Release() {}
    A::TCameraType CameraType() const { return A::ECameraOnBoard; }
    A::TCameraType CameraType(TInt aCameraIndex) const { return IsCameraPresent(aCameraIndex) ? A::ECameraOnBoard : A::ECameraUnknown; }
    TBool IsCameraPresent() const { return ETrue; }
    TBool IsCameraPresent(TInt aCameraIndex) const { return aCameraIndex==0 || aCameraIndex==1; }
    TInt CameraIndex() const { return iIndex; }
    TInt SupportedStabilizationModes() const { return 0; }
    A::TStabilizationMode StabilizationMode() const { return static_cast<A::TStabilizationMode>(0); }
    void SetStabilizationMode(A::TStabilizationMode) {}
    TInt SupportedFocusModes() const { return 0; }
    A::TFocusMode FocusMode() const { return static_cast<A::TFocusMode>(0); }
    void SetFocusMode(A::TFocusMode) {}
    TInt SupportedFocusRanges() const { return 0; }
    A::TFocusRange FocusRange() const { return static_cast<A::TFocusRange>(0); }
    void SetFocusRange(A::TFocusRange) {}
    TInt SupportedAutoFocusTypes() const { return 0; }
    A::TAutoFocusType AutoFocusType() const { return static_cast<A::TAutoFocusType>(0); }
    void SetAutoFocusType(A::TAutoFocusType) {}
    TInt SupportedAutoFocusAreas() const { return 0; }
    A::TAutoFocusArea AutoFocusArea() const { return static_cast<A::TAutoFocusArea>(0); }
    void SetAutoFocusArea(A::TAutoFocusArea) {}
    TInt FocusDistance() const { return 0; }
    void SetFocusDistance(TInt) {}
    TInt GetMinFocalLength() const { return 0; }
    void GetSupportedIsoRatesL(RArray<TInt>& aSupportedIsoRates) const { aSupportedIsoRates.AppendL(0); }
    TInt IsoRate() const { return 0; }
    void SetIsoRate(TInt) {}
    void GetAperturesL(RArray<TInt>&, TValueInfo& aInfo) const { aInfo=ENotActive; }
    TInt Aperture() const { return 0; }
    void SetAperture(TInt) {}
    void GetShutterSpeedsL(RArray<TInt>&, TValueInfo& aInfo) const { aInfo=ENotActive; }
    TInt ShutterSpeed() const { return 0; }
    void SetShutterSpeed(TInt) {}
    TInt SupportedMeteringModes() const { return 0; }
    A::TMeteringMode MeteringMode() const { return static_cast<A::TMeteringMode>(0); }
    void SetMeteringMode(A::TMeteringMode) {}
    TInt SupportedDriveModes() const { return 1; }
    A::TDriveMode DriveMode() const { return static_cast<A::TDriveMode>(1); }
    void SetDriveMode(A::TDriveMode) {}
    TInt SupportedBracketModes() const { return 0; }
    A::TBracketMode BracketMode() const { return static_cast<A::TBracketMode>(0); }
    void SetBracketMode(A::TBracketMode) {}
    TInt SupportedBracketParameters() const { return 0; }
    A::TBracketParameter BracketParameter() const { return static_cast<A::TBracketParameter>(0); }
    void SetBracketParameter(A::TBracketParameter) {}
    TInt SupportedBracketSteps() const { return 0; }
    A::TBracketStep BracketStep() const { return static_cast<A::TBracketStep>(0); }
    void SetBracketStep(A::TBracketStep) {}
    void GetBracketMerge(TInt& aStartIndex, TInt& aFrames) const { aStartIndex=aFrames=0; }
    void SetBracketMerge(TInt, TInt) {}
    TInt SupportedFlashModes() const { return 0; }
    CCamera::TFlash FlashMode() const { return static_cast<CCamera::TFlash>(0); }
    void SetFlashMode(CCamera::TFlash) {}
    TBool RedEyeReduceOn() const { return 0; }
    void SetRedEyeReduceOn(TBool) {}
    void GetFlashCompensationStepsL(RArray<TInt>&, TValueInfo& aInfo) const { aInfo=ENotActive; }
    TInt FlashCompensationStep() const { return 0; }
    TInt GetFlashCompensationStep(TInt& aFlashCompensationStep) const { aFlashCompensationStep=0; return KErrNone; }
    void SetFlashCompensationStep(TInt) {}
    void GetFlashCompensationRangeInSteps(TInt& aNegativeCompensation, TInt& aPositiveCompensation) const { aNegativeCompensation=aPositiveCompensation=0; }
    TInt FlashCompensation() const { return 0; }
    TInt GetFlashCompensation(TInt& aFlashCompensation) const { aFlashCompensation=0; return KErrNone; }
    void SetFlashCompensation(TInt) {}
    TBool IsExternalFlashPresent() const { return 0; }
    void GetManualFlashPowerLevelsL(RArray<TInt>&, TValueInfo& aInfo) const { aInfo=ENotActive; }
    TInt ManualFlashPowerLevel() const { return 0; }
    void SetManualFlashPowerLevel(TInt) {}
    TInt SupportedExposureModes() const { return 0; }
    CCamera::TExposure ExposureMode() const { return static_cast<CCamera::TExposure>(0); }
    void SetExposureMode(CCamera::TExposure) {}
    void GetExposureCompensationStepsL(RArray<TInt>& aExposureCompensationSteps, TValueInfo& aInfo) const { aExposureCompensationSteps.AppendL(50); aInfo=EDiscreteSteps; }
    TInt ExposureCompensationStep() const { return 50; }
    TInt GetExposureCompensationStep(TInt& aExposureCompensationStep) const { aExposureCompensationStep=50; return KErrNone; }
    void SetExposureCompensationStep(TInt) {}
    void GetExposureCompensationRangeInSteps(TInt& aNegativeCompensation, TInt& aPositiveCompensation) const { aNegativeCompensation=aPositiveCompensation=0; }
    TInt ExposureCompensation() const { return 0; }
    TInt GetExposureCompensation(TInt& aExposureCompensation) const { aExposureCompensation=0; return KErrNone; }
    void SetExposureCompensation(TInt) {}
    TInt SupportedWhiteBalanceModes() const { return 0; }
    CCamera::TWhiteBalance WhiteBalanceMode() const { return static_cast<CCamera::TWhiteBalance>(0); }
    void SetWhiteBalanceMode(CCamera::TWhiteBalance) {}
    TBool ApertureExposureLockOn() const { return 0; }
    void SetApertureExposureLockOn(TBool) {}
    TBool ShootClickOn() const { return 0; }
    void SetShootClickOn(TBool) {}
    void GetTimerIntervalsL(RArray<TInt>&, TValueInfo& aInfo) const { aInfo=ENotActive; }
    TInt TimerInterval() const { return 0; }
    void SetTimerInterval(TInt) {}
    void GetTimeLapsePeriodRange(TTime& aTimeLapseMin, TTime& aTimeLapseMax) const { aTimeLapseMin=aTimeLapseMax=TTime(0); }
    void GetTimeLapse(TTime& aStart, TTime& aEnd, TTime& aInterval) const { aStart=aEnd=aInterval=TTime(0); }
    void SetTimeLapse(const TTime&, const TTime&, const TTime&) {}
    A::TPictureOrientation PictureOrientation() const { return static_cast<A::TPictureOrientation>(0); }
    void SetPictureOrientation(A::TPictureOrientation) {}
    TInt SupportedPixelAspectRatios() const { return 0; }
    A::TPixelAspectRatio PixelAspectRatio() const { return static_cast<A::TPixelAspectRatio>(0); }
    void SetPixelAspectRatio(A::TPixelAspectRatio) {}
    TInt SupportedYuvRanges() const { return 0; }
    A::TYuvRange YuvRange() const { return static_cast<A::TYuvRange>(0); }
    void SetYuvRange(A::TYuvRange) {}
    TInt BurstImages() const { return 1; }
    void SetBurstImages(TInt) {}
    void GetOpticalZoomStepsL(RArray<TInt>& aOpticalZoomSteps, TValueInfo& aInfo) const { aOpticalZoomSteps.AppendL(100); aInfo=EDiscreteSteps; }
    TInt OpticalZoom() const { return 100; }
    void SetOpticalZoom(TInt) {}
    void GetDigitalZoomStepsL(RArray<TInt>& aDigitalZoomSteps, TValueInfo& aInfo) const { aDigitalZoomSteps.AppendL(100); aInfo=EDiscreteSteps; }
    TInt DigitalZoom() const { return 100; }
    void SetDigitalZoom(TInt) {}
    TBool ExposureLockOn() const { return 0; }
    void SetExposureLockOn(TBool) {}
    TBool AutoFocusLockOn() const { return 0; }
    void SetAutoFocusLockOn(TBool) {}
    void GetSupportedSettingsL(RArray<TUid>&) const {}
    void GetActiveSettingsL(RArray<TUid>&) const {}
    void GetDisabledSettingsL(RArray<TUid>&) const {}
    TBool AutomaticSizeSelectionChangeOn() const { return 0; }
    void SetAutomaticSizeSelectionChangeOn(TBool) {}
    void GetSupportedContinuousAutoFocusTimeoutsL(RArray<TInt>&, TValueInfo& aInfo) const { aInfo=ENotActive; }
    TInt ContinuousAutoFocusTimeout() const { return 0; }
    void SetContinuousAutoFocusTimeout(TInt) {}
    TInt SupportedStabilizationEffects() const { return 0; }
    A::TStabilizationEffect StabilizationEffect() const { return static_cast<A::TStabilizationEffect>(0); }
    void SetStabilizationEffect(A::TStabilizationEffect) {}
    TInt SupportedStabilizationComplexityValues() const { return 0; }
    A::TStabilizationAlgorithmComplexity StabilizationComplexity() const { return static_cast<A::TStabilizationAlgorithmComplexity>(0); }
    void SetStabilizationComplexity(A::TStabilizationAlgorithmComplexity) {}
    A::TWBUnits SupportedWBUnits() const { return static_cast<A::TWBUnits>(0); }
    void GetWBRgbValue(TRgb& aValue) const { aValue=TRgb(255,255,255); }
    void SetWBRgbValue(const TRgb&) {}
    void GetWBSupportedColorTemperaturesL(RArray<TInt>&, TValueInfo& aInfo) const { aInfo=ENotActive; }
    TInt WBColorTemperature() const { return 0; }
    void SetWBColorTemperature(TInt) {}

    void GetSupportedTransformationsL(RArray<TUid>&) const {}
    void GetActiveTransformationsL(RArray<TUid>&) const {}
    void GetTransformationSupportedValuesL(TUid,RArray<TInt>&,TValueInfo& info) const { info=ENotActive; }
    TInt TransformationValue(TUid) const { return 0; }
    TInt GetTransformationValue(TUid,TInt& value) const { value=0; return KErrNotSupported; }
    void SetTransformationValue(TUid,TInt) {}
    void GetActiveTransformSequenceL(RArray<TUid>&) const {}
    void SetActiveTransformSequenceL(RArray<TUid>&) {}
    void SetSourceRect(const TRect&) {}
    void GetSourceRect(TRect& area) const { area=TRect(0,0,320,240); }

    void SetOrientationModeL(TInt) {}
    void HintDirectVideoCaptureL(TVideoCodec,TVideoProfile,const TSize&) {}
    void HintVideoCaptureL(CCamera::TFormat,TInt,TInt) {}
    void HintStillCaptureL(CCamera::TFormat,TInt) {}

    void PauseViewFinderDirectL() { iPaused=ETrue; }
    void ResumeViewFinderDirectL() { iPaused=EFalse; }
    D::TViewFinderState ViewFinderState() const
        {
        if (!iCamera->ViewFinderActive()) return D::EViewFinderInActive;
        return iPaused ? D::EViewFinderPause : D::EViewFinderActive;
        }
    };
#endif

#endif
