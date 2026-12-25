#ifndef IFZ_CAMERA93_BASE_H
#define IFZ_CAMERA93_BASE_H

#include <ecam.h>

// The PDK introduces CCameraPlugin as the friend that can construct CCamera.
// The provider implements the original N93 API, with no newer plugin state.
#ifdef IFZ_CAMERA_PDK
inline CCamera::CCamera()
{
}

class CCameraPlugin : public CCamera
{
};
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
class TFixedSettings : public MCameraAdvancedSettings,
                       public MCameraImageProcessing,
                       public MCameraDirectViewFinder,
                       public MCameraUIOrientationOverride,
                       public MCameraUseCaseHint,
                       public MCameraOrientation,
                       public MCameraAdvancedSettings3
{
    typedef CCamera::CCameraAdvancedSettings AdvancedSettings;
    typedef CCamera::CCameraDirectViewFinder DirectViewFinder;

public:
    TInt iCameraIndex;
    TBool iViewFinderPaused;
    CCamera* iCamera;

    MCameraOrientation::TOrientation Orientation() const
    {
        return MCameraOrientation::EOrientation0;
    }

    void SetOrientationL(MCameraOrientation::TOrientation)
    {
    }

    TUint32 SupportedOrientations() const
    {
        return MCameraOrientation::EOrientation0;
    }

    // FP2 CamMojave uses the still-specific steps when applying the
    // last zoom level. A fixed sensor always has a 1x setting.
    void GetDigitalZoomStepsForStillL(RArray<TInt>& zoomSteps, TValueInfo& valueInfo, TInt,
                                      CCamera::TFormat, TBool& influencesOtherSettings) const
    {
        influencesOtherSettings = EFalse;
        GetDigitalZoomStepsL(zoomSteps, valueInfo);
    }

    void GetDigitalZoomStepsForVideoL(RArray<TInt>&, TValueInfo& valueInfo, TInt, TInt,
                                      CCamera::TFormat, TBool& influencesOtherSettings,
                                      CCamera::TExposure) const
    {
        influencesOtherSettings = EFalse;
        valueInfo = ENotActive;
    }

    void GetSupportedISORateTypeL(TInt& isoRateTypes) const
    {
        isoRateTypes = AdvancedSettings::EISOAutoUnPrioritised;
    }

    void SetISORate(AdvancedSettings::TISORateType, TInt)
    {
    }

    void GetISORateL(AdvancedSettings::TISORateType& isoRateType, TInt& rateParameter,
                     TInt& isoRate) const
    {
        isoRateType = AdvancedSettings::EISOAutoUnPrioritised;
        isoRate = 0;
        rateParameter = 0;
    }

    void SetReferenceScreen(CWsScreenDevice&)
    {
    }

    void GetPreCaptureWarningSupportedL(AdvancedSettings::TCameraMode, TInt& warningFlags) const
    {
        warningFlags = 0;
    }

    void SubscribeToPreCaptureWarningL(TInt)
    {
    }

    void UnSubscribePreCaptureWarningL()
    {
    }

    void GetPreCaptureWarningL(TInt& warning) const
    {
        warning = 0;
    }

    void GetSupportedAFAssistantLightL(TInt& lightModes) const
    {
        lightModes = 0;
    }

    void GetAFAssistantLightL(AdvancedSettings::TAFAssistantLight& light) const
    {
        light = static_cast<AdvancedSettings::TAFAssistantLight>(0);
    }

    void SetAFAssistantLight(AdvancedSettings::TAFAssistantLight)
    {
    }

    void Release()
    {
    }

    AdvancedSettings::TCameraType CameraType() const
    {
        return AdvancedSettings::ECameraOnBoard;
    }

    AdvancedSettings::TCameraType CameraType(TInt cameraIndex) const
    {
        if (IsCameraPresent(cameraIndex))
        {
            return AdvancedSettings::ECameraOnBoard;
        }
        return AdvancedSettings::ECameraUnknown;
    }

    TBool IsCameraPresent() const
    {
        return ETrue;
    }

    TBool IsCameraPresent(TInt cameraIndex) const
    {
        return cameraIndex == 0 || cameraIndex == 1;
    }

    TInt CameraIndex() const
    {
        return iCameraIndex;
    }

    TInt SupportedStabilizationModes() const
    {
        return 0;
    }

    AdvancedSettings::TStabilizationMode StabilizationMode() const
    {
        return static_cast<AdvancedSettings::TStabilizationMode>(0);
    }

    void SetStabilizationMode(AdvancedSettings::TStabilizationMode)
    {
    }

    TInt SupportedFocusModes() const
    {
        return 0;
    }

    AdvancedSettings::TFocusMode FocusMode() const
    {
        return static_cast<AdvancedSettings::TFocusMode>(0);
    }

    void SetFocusMode(AdvancedSettings::TFocusMode)
    {
    }

    TInt SupportedFocusRanges() const
    {
        return 0;
    }

    AdvancedSettings::TFocusRange FocusRange() const
    {
        return static_cast<AdvancedSettings::TFocusRange>(0);
    }

    void SetFocusRange(AdvancedSettings::TFocusRange)
    {
    }

    TInt SupportedAutoFocusTypes() const
    {
        return 0;
    }

    AdvancedSettings::TAutoFocusType AutoFocusType() const
    {
        return static_cast<AdvancedSettings::TAutoFocusType>(0);
    }

    void SetAutoFocusType(AdvancedSettings::TAutoFocusType)
    {
    }

    TInt SupportedAutoFocusAreas() const
    {
        return 0;
    }

    AdvancedSettings::TAutoFocusArea AutoFocusArea() const
    {
        return static_cast<AdvancedSettings::TAutoFocusArea>(0);
    }

    void SetAutoFocusArea(AdvancedSettings::TAutoFocusArea)
    {
    }

    TInt FocusDistance() const
    {
        return 0;
    }

    void SetFocusDistance(TInt)
    {
    }

    TInt GetMinFocalLength() const
    {
        return 0;
    }

    void GetSupportedIsoRatesL(RArray<TInt>& supportedIsoRates) const
    {
        supportedIsoRates.AppendL(0);
    }

    TInt IsoRate() const
    {
        return 0;
    }

    void SetIsoRate(TInt)
    {
    }

    void GetAperturesL(RArray<TInt>&, TValueInfo& valueInfo) const
    {
        valueInfo = ENotActive;
    }

    TInt Aperture() const
    {
        return 0;
    }

    void SetAperture(TInt)
    {
    }

    void GetShutterSpeedsL(RArray<TInt>&, TValueInfo& valueInfo) const
    {
        valueInfo = ENotActive;
    }

    TInt ShutterSpeed() const
    {
        return 0;
    }

    void SetShutterSpeed(TInt)
    {
    }

    TInt SupportedMeteringModes() const
    {
        return 0;
    }

    AdvancedSettings::TMeteringMode MeteringMode() const
    {
        return static_cast<AdvancedSettings::TMeteringMode>(0);
    }

    void SetMeteringMode(AdvancedSettings::TMeteringMode)
    {
    }

    TInt SupportedDriveModes() const
    {
        return 1;
    }

    AdvancedSettings::TDriveMode DriveMode() const
    {
        return static_cast<AdvancedSettings::TDriveMode>(1);
    }

    void SetDriveMode(AdvancedSettings::TDriveMode)
    {
    }

    TInt SupportedBracketModes() const
    {
        return 0;
    }

    AdvancedSettings::TBracketMode BracketMode() const
    {
        return static_cast<AdvancedSettings::TBracketMode>(0);
    }

    void SetBracketMode(AdvancedSettings::TBracketMode)
    {
    }

    TInt SupportedBracketParameters() const
    {
        return 0;
    }

    AdvancedSettings::TBracketParameter BracketParameter() const
    {
        return static_cast<AdvancedSettings::TBracketParameter>(0);
    }

    void SetBracketParameter(AdvancedSettings::TBracketParameter)
    {
    }

    TInt SupportedBracketSteps() const
    {
        return 0;
    }

    AdvancedSettings::TBracketStep BracketStep() const
    {
        return static_cast<AdvancedSettings::TBracketStep>(0);
    }

    void SetBracketStep(AdvancedSettings::TBracketStep)
    {
    }

    void GetBracketMerge(TInt& startIndex, TInt& frameCount) const
    {
        frameCount = 0;
        startIndex = 0;
    }

    void SetBracketMerge(TInt, TInt)
    {
    }

    TInt SupportedFlashModes() const
    {
        return 0;
    }

    CCamera::TFlash FlashMode() const
    {
        return static_cast<CCamera::TFlash>(0);
    }

    void SetFlashMode(CCamera::TFlash)
    {
    }

    TBool RedEyeReduceOn() const
    {
        return 0;
    }

    void SetRedEyeReduceOn(TBool)
    {
    }

    void GetFlashCompensationStepsL(RArray<TInt>&, TValueInfo& valueInfo) const
    {
        valueInfo = ENotActive;
    }

    TInt FlashCompensationStep() const
    {
        return 0;
    }

    TInt GetFlashCompensationStep(TInt& flashCompensationStep) const
    {
        flashCompensationStep = 0;
        return KErrNone;
    }

    void SetFlashCompensationStep(TInt)
    {
    }

    void GetFlashCompensationRangeInSteps(TInt& negativeCompensation,
                                          TInt& positiveCompensation) const
    {
        positiveCompensation = 0;
        negativeCompensation = 0;
    }

    TInt FlashCompensation() const
    {
        return 0;
    }

    TInt GetFlashCompensation(TInt& flashCompensation) const
    {
        flashCompensation = 0;
        return KErrNone;
    }

    void SetFlashCompensation(TInt)
    {
    }

    TBool IsExternalFlashPresent() const
    {
        return 0;
    }

    void GetManualFlashPowerLevelsL(RArray<TInt>&, TValueInfo& valueInfo) const
    {
        valueInfo = ENotActive;
    }

    TInt ManualFlashPowerLevel() const
    {
        return 0;
    }

    void SetManualFlashPowerLevel(TInt)
    {
    }

    TInt SupportedExposureModes() const
    {
        return 0;
    }

    CCamera::TExposure ExposureMode() const
    {
        return static_cast<CCamera::TExposure>(0);
    }

    void SetExposureMode(CCamera::TExposure)
    {
    }

    void GetExposureCompensationStepsL(RArray<TInt>& exposureCompensationSteps,
                                       TValueInfo& valueInfo) const
    {
        exposureCompensationSteps.AppendL(50);
        valueInfo = EDiscreteSteps;
    }

    TInt ExposureCompensationStep() const
    {
        return 50;
    }

    TInt GetExposureCompensationStep(TInt& exposureCompensationStep) const
    {
        exposureCompensationStep = 50;
        return KErrNone;
    }

    void SetExposureCompensationStep(TInt)
    {
    }

    void GetExposureCompensationRangeInSteps(TInt& negativeCompensation,
                                             TInt& positiveCompensation) const
    {
        positiveCompensation = 0;
        negativeCompensation = 0;
    }

    TInt ExposureCompensation() const
    {
        return 0;
    }

    TInt GetExposureCompensation(TInt& exposureCompensation) const
    {
        exposureCompensation = 0;
        return KErrNone;
    }

    void SetExposureCompensation(TInt)
    {
    }

    TInt SupportedWhiteBalanceModes() const
    {
        return 0;
    }

    CCamera::TWhiteBalance WhiteBalanceMode() const
    {
        return static_cast<CCamera::TWhiteBalance>(0);
    }

    void SetWhiteBalanceMode(CCamera::TWhiteBalance)
    {
    }

    TBool ApertureExposureLockOn() const
    {
        return 0;
    }

    void SetApertureExposureLockOn(TBool)
    {
    }

    TBool ShootClickOn() const
    {
        return 0;
    }

    void SetShootClickOn(TBool)
    {
    }

    void GetTimerIntervalsL(RArray<TInt>&, TValueInfo& valueInfo) const
    {
        valueInfo = ENotActive;
    }

    TInt TimerInterval() const
    {
        return 0;
    }

    void SetTimerInterval(TInt)
    {
    }

    void GetTimeLapsePeriodRange(TTime& minimumPeriod, TTime& maximumPeriod) const
    {
        maximumPeriod = TTime(0);
        minimumPeriod = maximumPeriod;
    }

    void GetTimeLapse(TTime& start, TTime& end, TTime& interval) const
    {
        interval = TTime(0);
        end = interval;
        start = end;
    }

    void SetTimeLapse(const TTime&, const TTime&, const TTime&)
    {
    }

    AdvancedSettings::TPictureOrientation PictureOrientation() const
    {
        return static_cast<AdvancedSettings::TPictureOrientation>(0);
    }

    void SetPictureOrientation(AdvancedSettings::TPictureOrientation)
    {
    }

    TInt SupportedPixelAspectRatios() const
    {
        return 0;
    }

    AdvancedSettings::TPixelAspectRatio PixelAspectRatio() const
    {
        return static_cast<AdvancedSettings::TPixelAspectRatio>(0);
    }

    void SetPixelAspectRatio(AdvancedSettings::TPixelAspectRatio)
    {
    }

    TInt SupportedYuvRanges() const
    {
        return 0;
    }

    AdvancedSettings::TYuvRange YuvRange() const
    {
        return static_cast<AdvancedSettings::TYuvRange>(0);
    }

    void SetYuvRange(AdvancedSettings::TYuvRange)
    {
    }

    TInt BurstImages() const
    {
        return 1;
    }

    void SetBurstImages(TInt)
    {
    }

    void GetOpticalZoomStepsL(RArray<TInt>& opticalZoomSteps, TValueInfo& valueInfo) const
    {
        opticalZoomSteps.AppendL(100);
        valueInfo = EDiscreteSteps;
    }

    TInt OpticalZoom() const
    {
        return 100;
    }

    void SetOpticalZoom(TInt)
    {
    }

    void GetDigitalZoomStepsL(RArray<TInt>& digitalZoomSteps, TValueInfo& valueInfo) const
    {
        digitalZoomSteps.AppendL(100);
        valueInfo = EDiscreteSteps;
    }

    TInt DigitalZoom() const
    {
        return 100;
    }

    void SetDigitalZoom(TInt)
    {
    }

    TBool ExposureLockOn() const
    {
        return 0;
    }

    void SetExposureLockOn(TBool)
    {
    }

    TBool AutoFocusLockOn() const
    {
        return 0;
    }

    void SetAutoFocusLockOn(TBool)
    {
    }

    void GetSupportedSettingsL(RArray<TUid>&) const
    {
    }

    void GetActiveSettingsL(RArray<TUid>&) const
    {
    }

    void GetDisabledSettingsL(RArray<TUid>&) const
    {
    }

    TBool AutomaticSizeSelectionChangeOn() const
    {
        return 0;
    }

    void SetAutomaticSizeSelectionChangeOn(TBool)
    {
    }

    void GetSupportedContinuousAutoFocusTimeoutsL(RArray<TInt>&, TValueInfo& valueInfo) const
    {
        valueInfo = ENotActive;
    }

    TInt ContinuousAutoFocusTimeout() const
    {
        return 0;
    }

    void SetContinuousAutoFocusTimeout(TInt)
    {
    }

    TInt SupportedStabilizationEffects() const
    {
        return 0;
    }

    AdvancedSettings::TStabilizationEffect StabilizationEffect() const
    {
        return static_cast<AdvancedSettings::TStabilizationEffect>(0);
    }

    void SetStabilizationEffect(AdvancedSettings::TStabilizationEffect)
    {
    }

    TInt SupportedStabilizationComplexityValues() const
    {
        return 0;
    }

    AdvancedSettings::TStabilizationAlgorithmComplexity StabilizationComplexity() const
    {
        return static_cast<AdvancedSettings::TStabilizationAlgorithmComplexity>(0);
    }

    void SetStabilizationComplexity(AdvancedSettings::TStabilizationAlgorithmComplexity)
    {
    }

    AdvancedSettings::TWBUnits SupportedWBUnits() const
    {
        return static_cast<AdvancedSettings::TWBUnits>(0);
    }

    void GetWBRgbValue(TRgb& whiteBalance) const
    {
        whiteBalance = TRgb(255, 255, 255);
    }

    void SetWBRgbValue(const TRgb&)
    {
    }

    void GetWBSupportedColorTemperaturesL(RArray<TInt>&, TValueInfo& valueInfo) const
    {
        valueInfo = ENotActive;
    }

    TInt WBColorTemperature() const
    {
        return 0;
    }

    void SetWBColorTemperature(TInt)
    {
    }

    void GetSupportedTransformationsL(RArray<TUid>&) const
    {
    }

    void GetActiveTransformationsL(RArray<TUid>&) const
    {
    }

    void GetTransformationSupportedValuesL(TUid, RArray<TInt>&, TValueInfo& valueInfo) const
    {
        valueInfo = ENotActive;
    }

    TInt TransformationValue(TUid) const
    {
        return 0;
    }

    TInt GetTransformationValue(TUid, TInt& value) const
    {
        value = 0;
        return KErrNotSupported;
    }

    void SetTransformationValue(TUid, TInt)
    {
    }

    void GetActiveTransformSequenceL(RArray<TUid>&) const
    {
    }

    void SetActiveTransformSequenceL(RArray<TUid>&)
    {
    }

    void SetSourceRect(const TRect&)
    {
    }

    void GetSourceRect(TRect& sourceArea) const
    {
        sourceArea = TRect(0, 0, 320, 240);
    }

    void SetOrientationModeL(TInt)
    {
    }

    void HintDirectVideoCaptureL(TVideoCodec, TVideoProfile, const TSize&)
    {
    }

    void HintVideoCaptureL(CCamera::TFormat, TInt, TInt)
    {
    }

    void HintStillCaptureL(CCamera::TFormat, TInt)
    {
    }

    void PauseViewFinderDirectL()
    {
        iViewFinderPaused = ETrue;
    }

    void ResumeViewFinderDirectL()
    {
        iViewFinderPaused = EFalse;
    }

    DirectViewFinder::TViewFinderState ViewFinderState() const
    {
        if (!iCamera->ViewFinderActive())
        {
            return DirectViewFinder::EViewFinderInActive;
        }
        if (iViewFinderPaused)
        {
            return DirectViewFinder::EViewFinderPause;
        }
        return DirectViewFinder::EViewFinderActive;
    }
};
#endif

#endif
